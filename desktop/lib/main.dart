import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:math' as math;

import 'package:desktop_ui/desktop_ui.dart';
import 'package:desktop_drop/desktop_drop.dart';
import 'package:file_selector/file_selector.dart';
import 'package:flutter/services.dart';
import 'package:flutter_lucide_animated/flutter_lucide_animated.dart' as lucide;
import 'package:local_notifier/local_notifier.dart';
import 'package:material_ui/material_ui.dart';
import 'package:path/path.dart' as p;
import 'package:tray_manager/tray_manager.dart';
import 'package:window_manager/window_manager.dart';

import 'backend.dart';

export 'package:desktop_ui/desktop_ui.dart' show DialogFrame, Panel, showMotionDialog;

part 'dashboard.dart';
part 'dialogs.dart';
part 'job_queue.dart';

const title = '本地字幕生成工具';

typedef _Appearance = ({ThemeMode mode, Color? accent});

String _energyAmount(num wh) =>
    wh < .01 ? '${(wh * 1000).toStringAsFixed(2)} mWh' : '${wh.toStringAsFixed(2)} Wh';

String _energyLabel(Json energy) {
  if (energy.isEmpty) return '';
  final wh = energy['wh'] as num?;
  if (wh == null) return '本次耗电无法估算';
  final sources = object(energy['by_source']);
  final scope = sources.length == 1 ? sources.keys.first : '分段计量';
  final prefix = energy['partial'] == true ? '已采样时段' : '本次';
  final degrees = (wh / 1000).toStringAsFixed(5);
  final unit = wh >= .01 ? '（$degrees 度）' : '';
  return '$prefix耗电约 ${_energyAmount(wh)}$unit · $scope';
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await windowManager.ensureInitialized();
  final state = DesktopState();
  await state.watchWindowsMotion();
  await state.loadWindowState();
  runApp(SubtitleApp(state: state));
  await windowManager.waitUntilReadyToShow(
    WindowOptions(title: title, size: state.savedSize, center: state.savedPosition == null),
    () async {
      if (state.savedPosition case final position?) await windowManager.setPosition(position);
      if (state.savedWindow['maximized'] == true) await windowManager.maximize();
      await state.syncWindowBrightness();
      await windowManager.show();
      await windowManager.focus();
    },
  );
  await state.start();
}

// State is updated immediately. Only rendering is batched, never task commands or data.
class _PanelUpdates extends ChangeNotifier {
  Timer? _timer;

  void schedule(int milliseconds) {
    _timer ??= Timer(Duration(milliseconds: milliseconds), refresh);
  }

  void refresh() {
    cancel();
    notifyListeners();
  }

  void cancel() {
    _timer?.cancel();
    _timer = null;
  }
}

class DesktopState extends ChangeNotifier
    with WindowListener, TrayListener, WidgetsBindingObserver {
  static const _motionChannel = OptionalMethodChannel('subtitle_tool/windows_motion');
  final _windowsReduceMotion = ValueNotifier(false);
  final messenger = GlobalKey<ScaffoldMessengerState>();
  final navigator = GlobalKey<NavigatorState>();
  final directory = TextEditingController();
  final themeUpdates = _PanelUpdates();
  late final _JobQueue queue = _JobQueue(_syncSelection);

  void _syncSelection() {
    if (busy == 'pipeline') {
      unawaited(
        run(() async {
          await call('change_queue', ['unchecked', queue.unchecked]);
        }),
      );
    }
  }

  final progressUpdates = _PanelUpdates();
  final previewUpdates = _PanelUpdates();
  final logUpdates = _PanelUpdates();
  final modelUpdates = _PanelUpdates();
  final hardware = ValueNotifier<Json>({});
  String _runEnergy = '';
  final logs = ListQueue<Json>();
  final queueScroll = ScrollController();
  Json initial = {};
  Json settings = {};
  Json models = {};
  Json results = {};
  String hold = 'running';
  bool get canPause =>
      ready && pause == null && const {'pipeline', 'embed', 'extract'}.contains(busy);
  String get displayStatus => switch (hold) {
    'pending' => '正在暂停',
    'paused' => '已暂停',
    _ => status,
  };
  Json savedWindow = {};
  Json? pause;
  Backend? backend;
  StreamSubscription<Json>? _events;
  RandomAccessFile? _instance;
  Timer? _windowTimer;
  Future<void> _windowSave = Future.value();
  Offset? _normalPosition;
  Size? _normalSize;
  bool ready = false;
  bool trayReady = false;
  bool notifierReady = false;
  bool closing = false;
  bool translate = true;
  bool _awaitingResult = false;
  Object? completion;
  bool showStageMotion = true;
  String? busy;
  String? output;
  String status = '正在连接后端';
  String stage = '当前阶段';
  String overallDetail = '等待开始';
  String stageDetail = '';
  String counter = '已转写 0 · 已翻译 0 · 缓存 0';
  String modelDetail = '';
  int overall = 0, stagePercent = 0, previewVersion = 0, previewMotion = 0;
  int previewSession = 0;
  PreviewData preview = PreviewData();
  Future<bool> Function()? _confirmEditorExit;
  bool _confirmingChanges = false;
  bool _savingSubtitle = false;
  _Appearance _savedAppearance = (mode: ThemeMode.system, accent: null);
  _Appearance? _previewAppearance;

  _Appearance get appearance => _previewAppearance ?? _savedAppearance;

  bool get idle => ready && busy == null;
  List<String> extensions(String key) => array(initial[key]).cast<String>();

  File get stateFile {
    final appData = Platform.environment['APPDATA'] ?? Directory.systemTemp.path;
    return File(p.join(appData, 'SubtitleTool', 'window-state.json'));
  }

  Size get savedSize => Size(
    (savedWindow['width'] as num?)?.toDouble() ?? 1280,
    (savedWindow['height'] as num?)?.toDouble() ?? 880,
  );

  Offset? get savedPosition {
    final x = savedWindow['x'];
    final y = savedWindow['y'];
    return x is num && y is num ? Offset(x.toDouble(), y.toDouble()) : null;
  }

  Future<void> loadWindowState() async {
    final legacy = File(p.join(Platform.environment['APPDATA'] ?? '', title, 'window-state.json'));
    try {
      final source = await stateFile.exists() ? stateFile : legacy;
      savedWindow = object(jsonDecode(await source.readAsString()));
    } on Exception {
      savedWindow = {};
    }
    _savedAppearance = (
      mode: ThemeMode.values.firstWhere(
        (mode) => mode.name == savedWindow['theme'],
        orElse: () => ThemeMode.system,
      ),
      accent: parseHexColor(savedWindow['themeAccent']),
    );
    _normalSize = savedSize;
    _normalPosition = savedPosition;
    WidgetsBinding.instance.addObserver(this);
    windowManager.addListener(this);
    await windowManager.setPreventClose(true);
  }

  Future<void> start() async {
    try {
      final root = Backend.findRoot();
      final guard = await File(p.join(root, 'cache', 'flutter-instance.lock'))
          .create(recursive: true);
      final lock = await guard.open(mode: FileMode.append);
      try {
        await lock.lock();
        _instance = lock;
      } on FileSystemException {
        await lock.close();
        throw StateError('字幕工具的 Flutter 窗口已经打开。');
      }
      final client = backend = Backend(root);
      _events = client.events.stream.listen(_handle);
      initial = await client.start();
      settings = object(initial['settings']);
      directory.text = settings['default_video_dir'] as String? ?? '';
      // The active models own these snapshots. Do not retain the startup lists
      // after the live queue and the most recent run have changed.
      queue.replace(initial.remove('jobs'));
      results = object(initial.remove('results'));
      final size = object(initial['window']);
      await windowManager.setMinimumSize(
        Size(
          (size['min_width'] as num?)?.toDouble() ?? 920,
          (size['min_height'] as num?)?.toDouble() ?? 650,
        ),
      );
      if (savedWindow['width'] == null && size['width'] is num && size['height'] is num) {
        await windowManager.setSize(
          Size((size['width'] as num).toDouble(), (size['height'] as num).toDouble()),
        );
        await windowManager.center();
      }
      ready = true;
      _syncMonitor(WidgetsBinding.instance.lifecycleState);
      status = '就绪';
      // Optional tray and notification setup must not keep the dashboard disabled.
      themeUpdates.refresh();
      notifyListeners();
      log('应用就绪');
      if (queue.jobs.isNotEmpty) log('已恢复 ${queue.jobs.length} 个队列文件，等待手动开始');
      for (final warning in array(initial['warnings'])) {
        log(warning.toString(), 'WARNING');
      }
      try {
        await client.listenForHandoffs(initial['handoffPort'] as int, showWindow);
      } on SocketException catch (error) {
        log('下载器导入端口不可用：${error.message}', 'WARNING');
      }
      try {
        await trayManager.setIcon(p.join(root, 'subtitle_app', 'icon.ico'));
        await trayManager.setToolTip(title);
        await trayManager.setContextMenu(
          Menu(
            items: [
              MenuItem(key: 'show', label: '打开窗口'),
              MenuItem(key: 'quit', label: '彻底退出'),
            ],
          ),
        );
        trayManager.addListener(this);
        trayReady = true;
      } on Exception catch (error) {
        log('系统托盘初始化失败：$error', 'WARNING');
      }
      try {
        await localNotifier.setup(appName: title);
        notifierReady = true;
      } on Exception catch (error) {
        log('通知初始化失败：$error', 'WARNING');
      }
    } catch (error) {
      ready = false;
      status = '启动失败';
      overallDetail = _errorText(error);
      log(overallDetail, 'ERROR');
      await backend?.close();
      themeUpdates.refresh();
      notifyListeners();
    }
  }

  Future<dynamic> call(String command, [List<dynamic> args = const []]) =>
      backend!.call(command, args);

  Future<Json> analyze(
    String text, {
    required List<String> fields,
    List<dynamic> fallback = const [],
    bool paired = false,
    double? offset,
  }) async => object(
    await call('analyze', [
      text,
      fallback,
      paired,
      offset,
      if (initial['analyzeFields'] == true) fields,
    ]),
  );

  Future<void> run(Future<void> Function() operation) async {
    try {
      await operation();
    } catch (error) {
      final message = _errorText(error);
      log(message, 'ERROR');
      toast(message);
    }
  }

  Future<void> watchWindowsMotion() async {
    if (!Platform.isWindows) return;
    _motionChannel.setMethodCallHandler((call) async {
      if (call.method == 'changed') _windowsReduceMotion.value = call.arguments == true;
    });
    _windowsReduceMotion.value = await _motionChannel.invokeMethod<bool>('get') ?? false;
  }

  String _errorText(Object error) =>
      error.toString().replaceFirst(RegExp(r'^(Exception|Bad state): '), '');

  void toast(String message) {
    final host = messenger.currentState;
    if (host == null) return;
    host.clearSnackBars();
    host.showSnackBar(
      SnackBar(
        content: Text(message),
        duration: const Duration(milliseconds: 4500),
        behavior: SnackBarBehavior.floating,
        width: 420,
        showCloseIcon: true,
      ),
      snackBarAnimationStyle: DesktopMotion.enabled(host.context)
          ? const AnimationStyle(
              duration: DesktopMotion.content,
              reverseDuration: DesktopMotion.feedback,
            )
          : AnimationStyle.noAnimation,
    );
  }

  void log(String message, [String level = 'INFO', String trace = '']) {
    logs.add({
      'time': DateTime.now().toLocal().toString().substring(11, 19),
      'message': message,
      'level': level,
      'trace': trace,
    });
    final limit = (initial['maxLogs'] as int? ?? 500).clamp(1, 10000);
    while (logs.length > limit) {
      logs.removeFirst();
    }
    if (level == 'ERROR') {
      logUpdates.refresh();
    } else {
      logUpdates.schedule(120);
    }
  }

  Future<void> addPaths(List<String> paths, {bool checkDone = true}) async {
    if (paths.isEmpty) return;
    final result = object(await call('add', [paths, checkDone]));
    final message = '新增 ${result['added']} 个，跳过 ${result['skipped']} 个，无效 ${result['invalid']} 个';
    log(message);
    toast(message);
  }

  void setPreview(PreviewData value, {bool animate = false, bool live = false}) {
    previewVersion++;
    // A clear ends the old scroll session even if its table is still fading out.
    if (!live && value.file.isEmpty && value.text.isEmpty && value.fallback.isEmpty) {
      previewSession++;
    }
    preview = value;
    if (animate) previewMotion++;
    if (live) {
      previewUpdates.schedule(100);
    } else {
      previewUpdates.refresh();
    }
  }

  Future<void> refreshModels() async {
    if (busy == 'model') return;
    models = object(await call('model_states'));
    modelUpdates.refresh();
  }

  void applyPreview(PreviewData value) {
    setPreview(value, animate: true);
  }

  Future<bool> _confirmChanges(
    PreviewData draft,
    String title, {
    bool editorChanged = false,
  }) async {
    if (_confirmingChanges || _savingSubtitle) return false;
    if (!draft.dirty && !editorChanged) return true;
    final context = navigator.currentContext;
    if (context == null) return false;
    _confirmingChanges = true;
    try {
      final version = previewVersion;
      final save = await _askSaveChanges(context, title, draft.saveLabel);
      if (save == null || version != previewVersion) return false;
      if (!save) return true;
      final saved = await saveSubtitle(draft);
      if (saved == null || version != previewVersion) return false;
      setPreview(saved);
      return true;
    } catch (error) {
      log(_errorText(error), 'ERROR');
      toast(_errorText(error));
      return false;
    } finally {
      _confirmingChanges = false;
    }
  }

  Future<void> startProcessing({bool retry = false, Json? correction}) async {
    if (!idle || !await _confirmChanges(preview, '开始处理前保存预览修改吗？')) return;
    if (!idle || closing) return;
    await call('start_processing', [
      translate,
      retry,
      queue.unchecked,
      if (correction != null) correction,
    ]);
  }

  Future<void> openPreview(String path, {bool media = false}) async {
    if (!idle || _confirmEditorExit != null || !await _confirmChanges(preview, '切换文件前保存预览修改吗？'))
      return;
    final version = ++previewVersion;
    final result = object(await call('preview', [path, media]));
    if (version != previewVersion || _confirmEditorExit != null || closing) return;
    setPreview(
      PreviewData(
        text: result['text'] as String? ?? '',
        path: result['path'] as String?,
        revision: result['revision'] as String?,
        file: path,
      ),
      animate: true,
    );
  }

  Future<PreviewData?> saveSubtitle(PreviewData source) async {
    if (source.live || _savingSubtitle) return null;
    _savingSubtitle = true;
    try {
      var file = source.path;
      var name = source.comparison ? '双语对照.srt' : '字幕.srt';
      while (true) {
        final createOnly = file == null;
        file ??= await chooseSubtitleFile(name);
        if (file == null) return null;
        final result = object(
          await call('save_preview', [
            file,
            source.text,
            if (createOnly) ...[null, true] else if (source.revision != null) source.revision,
          ]),
        );
        if (result['conflict'] != true) {
          toast('字幕已保存');
          return source.saved(file, result['revision'] as String?);
        }
        final context = navigator.currentContext;
        if (context == null ||
            !await ask(
              context,
              createOnly ? '要换个文件名吗？' : '要另存一份字幕吗？',
              createOnly ? '该位置已有字幕或转写断点，请选择新文件名。取消后会保留当前编辑。' : '原字幕或转写断点已更改，未覆盖原文件。取消后会保留当前编辑。',
            ))
          return null;
        name = '${p.basenameWithoutExtension(file)}.edited.srt';
        file = null;
      }
    } finally {
      _savingSubtitle = false;
    }
  }

  Future<String?> chooseSubtitleFile(String name) async {
    final target = await getSaveLocation(suggestedName: name, acceptedTypeGroups: [srtType]);
    if (target == null) return null;
    return p.extension(target.path).isEmpty ? '${target.path}.srt' : target.path;
  }

  int _percent(dynamic value) => ((value as num?) ?? 0).round().clamp(0, 100);

  void _handle(Json event) {
    switch (event['type']) {
      case 'hardware':
        hardware.value = event;
        return;
      case 'queue':
        if (event['removed'] case final String path) {
          queue.removeCompleted(path);
        } else if (event['added'] case final List items) {
          queue.append(items);
        } else if (event['jobs'] is List) {
          queue.replace(event['jobs']);
        }
        return;
      case 'file_started':
      case 'file_waiting':
      case 'file_failed':
        queue.updateActivity(event['type'] as String, event['path'] as String);
        return;
      case 'results':
        results = object(event['summary']);
        _runEnergy = _energyLabel(object(results['energy']));
        logUpdates.refresh();
        return;
      case 'hold':
        hold = event['state'] as String;
      case 'busy':
        _runEnergy = '';
        hold = 'running';
        busy = event['kind'] as String?;
        if (busy != null) {
          completion = null;
          _awaitingResult = const {'pipeline', 'embed', 'extract'}.contains(busy);
          status =
              const {'pipeline': '处理中', 'model': '模型操作中', 'embed': '嵌入中', 'extract': '提取中'}[busy] ??
              '处理中';
        } else {
          _awaitingResult = false;
          if (!const {'完成', '已停止', '有失败'}.contains(status)) status = '就绪';
        }
      case 'batch':
        completion = null;
        overall = stagePercent = 0;
        showStageMotion = false;
        stage = '当前阶段';
        stageDetail = '';
        overallDetail = event['first'] == true
            ? '本批 ${event['total']} 个文件'
            : '开始处理新增的 ${event['total']} 个文件';
        counter = '已转写 0 · 已翻译 0 · 缓存 0';
        if (event['first'] == true) {
          output = null;
          setPreview(PreviewData());
          logUpdates.refresh();
        }
        progressUpdates.refresh();
        return;
      case 'progress':
        final next = _percent(event['percent']);
        showStageMotion = next >= stagePercent;
        stagePercent = next;
        stage = event['stage'] as String? ?? '处理中';
        stageDetail = event['detail'] as String? ?? '';
        if (event.containsKey('overall')) {
          overall = _percent(event['overall']);
          final remaining = event['remaining'];
          overallDetail =
              '第 ${event['idx']} / ${event['total']} 个${remaining == null || remaining == '--:--' ? '' : ' · 剩余 $remaining · 预计 ${event['eta']}'}';
        }
        progressUpdates.schedule(60);
        return;
      case 'media_progress':
        overall = _percent(100 * (event['index'] as num) / math.max(1, event['total'] as num));
        overallDetail = '第 ${event['index']} / ${event['total']} 个';
        progressUpdates.schedule(60);
        return;
      case 'counter':
        counter =
            '已转写 ${event['generated']}/${event['total']} · 已翻译 ${event['translated']}/${event['total']} · 缓存 ${event['cache']}';
        progressUpdates.schedule(60);
        return;
      case 'current':
      case 'language':
        stageDetail = event['message'].toString();
        progressUpdates.schedule(60);
        return;
      case 'preview_clear':
        setPreview(PreviewData());
        return;
      case 'preview_append':
        if (preview.rows.length < 100) {
          preview.append(event['message'].toString());
          previewVersion++;
          previewUpdates.schedule(100);
        }
        return;
      case 'preview':
      case 'translation_preview':
        setPreview(
          PreviewData.fromEvent(event, preview),
          live: event['type'] == 'translation_preview',
        );
        return;
      case 'output_path':
        output = event['path'] as String?;
        logUpdates.refresh();
        return;
      case 'model_progress':
        modelDetail = event['message'].toString();
        modelUpdates.refresh();
        return;
      case 'models':
        models = object(event['states']);
        modelDetail = '';
        modelUpdates.refresh();
        return;
      case 'pause_before_embed':
        pause = event;
        unawaited(_notify('字幕工具等待确认', '打开窗口确认是否嵌入字幕', onlyHidden: true));
        final context = navigator.currentContext;
        if (context != null)
          unawaited(showMotionDialog(context, PauseDialog(state: this, request: event)));
      case 'pause_closed':
        pause = null;
      case 'log':
        log(
          event['message'].toString(),
          event['level'] as String? ?? 'INFO',
          event['trace'] as String? ?? '',
        );
        if (busy != 'model') return;
        modelDetail = event['message'].toString();
        modelUpdates.refresh();
        return;
      case 'done':
        status = event['stopped'] == true
            ? '已停止'
            : event['failed'] == true
            ? '有失败'
            : '完成';
        if (_awaitingResult &&
            event['stopped'] == false &&
            event['failed'] == false &&
            (busy != 'pipeline' || (event['files'] as num? ?? 0) > 0)) {
          completion = Object();
        }
        _awaitingResult = false;
        if (status == '完成') overall = 100;
        showStageMotion = false;
        overallDetail = event['message'].toString();
        if (_runEnergy.isNotEmpty) overallDetail += ' · $_runEnergy';
        final duration = event['elapsed'];
        log(
          duration == null
              ? overallDetail
              : '$overallDetail · 耗时 $duration · ${event['files']} 个文件',
          status == '有失败' ? 'WARNING' : 'INFO',
        );
        unawaited(_notify(title, overallDetail));
      case 'error':
        _awaitingResult = false;
        completion = null;
        status = '有失败';
        showStageMotion = false;
        overallDetail = event['message'].toString();
        if (_runEnergy.isNotEmpty) overallDetail += ' · $_runEnergy';
        log(overallDetail, 'ERROR', event['trace'] as String? ?? '');
        if (busy == 'model') modelDetail = overallDetail;
        toast(overallDetail);
      case 'backend_closed':
        hardware.value = {'devices': []};
        _awaitingResult = false;
        completion = null;
        hold = 'running';
        ready = false;
        busy = null;
        pause = null;
        status = '后端已退出';
        log(event['message'].toString(), 'ERROR');
      default:
        return;
    }
    // Lifecycle changes refresh the dashboard immediately, including pending updates.
    progressUpdates.cancel();
    previewUpdates.cancel();
    logUpdates.cancel();
    notifyListeners();
  }

  Future<void> _notify(String heading, String body, {bool onlyHidden = false}) async {
    if (!notifierReady || (onlyHidden && await windowManager.isVisible())) return;
    try {
      final notice = LocalNotification(title: heading, body: body);
      notice.onClick = showWindow;
      await notice.show();
    } on Exception {
      // Completion and errors are still visible in the application log.
    }
  }

  Future<void> showWindow() async {
    if (await windowManager.isMinimized()) await windowManager.restore();
    await windowManager.show();
    await windowManager.focus();
  }

  void previewAppearance(_Appearance? value) {
    final previous = appearance;
    _previewAppearance = value;
    if (appearance == previous) return;
    themeUpdates.refresh();
    if (appearance.mode != previous.mode) unawaited(syncWindowBrightness());
  }

  Future<void> saveAppearance(_Appearance value) => _writeWindowState(appearance: value);

  Future<void> syncWindowBrightness() => windowManager.setBrightness(switch (appearance.mode) {
    ThemeMode.system => WidgetsBinding.instance.platformDispatcher.platformBrightness,
    ThemeMode.light => Brightness.light,
    ThemeMode.dark => Brightness.dark,
  });

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _syncMonitor(state);

  bool _monitorVisible = true;
  void _syncMonitor(AppLifecycleState? state) {
    final visible = state != AppLifecycleState.hidden && state != AppLifecycleState.paused;
    if (!ready || closing || visible == _monitorVisible) return;
    _monitorVisible = visible;
    unawaited(call('set_monitor_visible', [visible]).catchError((_) => null));
  }

  @override
  void didChangePlatformBrightness() {
    if (appearance.mode == ThemeMode.system && !closing) unawaited(syncWindowBrightness());
  }

  @override
  void onWindowMove() => _scheduleWindowSave();
  @override
  void onWindowResize() => _scheduleWindowSave();
  @override
  void onWindowMaximize() => _scheduleWindowSave();
  @override
  void onWindowUnmaximize() => _scheduleWindowSave();

  void _scheduleWindowSave() {
    _windowTimer?.cancel();
    _windowTimer = Timer(const Duration(milliseconds: 250), () => unawaited(saveWindow()));
  }

  Future<void> saveWindow() async {
    try {
      await _writeWindowState();
    } on Exception {
      // Window bounds are optional.
    }
  }

  Future<void> _writeWindowState({_Appearance? appearance}) {
    final save = _windowSave.then((_) async {
      final maximized = await windowManager.isMaximized();
      if (!maximized && !await windowManager.isMinimized()) {
        _normalPosition = await windowManager.getPosition();
        _normalSize = await windowManager.getSize();
      }
      final file = stateFile;
      final temporary = File('${file.path}.$pid.tmp');
      final stored = appearance ?? _savedAppearance;
      await file.parent.create(recursive: true);
      await temporary.writeAsString(
        jsonEncode({
          'theme': stored.mode.name,
          if (stored.accent case final accent?) 'themeAccent': formatHexColor(accent),
          'maximized': maximized,
          'x': _normalPosition?.dx,
          'y': _normalPosition?.dy,
          'width': _normalSize?.width,
          'height': _normalSize?.height,
        }),
        flush: true,
      );
      await temporary.rename(file.path);
      _savedAppearance = stored;
    });
    _windowSave = save.then<void>((_) {}, onError: (Object _, StackTrace _) {});
    return save;
  }

  @override
  void onWindowClose() {
    if (busy != null && trayReady) {
      unawaited(saveWindow());
      unawaited(windowManager.hide());
    } else {
      unawaited(quit());
    }
  }

  @override
  void onTrayIconMouseDown() => unawaited(showWindow());

  @override
  void onTrayIconRightMouseDown() => unawaited(trayManager.popUpContextMenu());

  @override
  void onTrayMenuItemClick(MenuItem item) {
    if (item.key == 'show') unawaited(showWindow());
    if (item.key == 'quit') unawaited(quit(confirm: true));
  }

  Future<void> quit({bool confirm = false}) async {
    if (closing) return;
    if (confirm && busy != null) {
      await showWindow();
      final context = navigator.currentContext;
      if (context == null || !await ask(context, '停止当前任务并彻底退出？')) return;
    }
    final editor = _confirmEditorExit;
    if (!await (editor?.call() ?? _confirmChanges(preview, '退出前保存预览修改吗？'))) return;
    if (closing) return;
    closing = true;
    _windowTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    await saveWindow();
    await windowManager.hide();
    await backend?.close();
    await _events?.cancel();
    progressUpdates.cancel();
    previewUpdates.cancel();
    logUpdates.cancel();
    await _instance?.close();
    if (trayReady) await trayManager.destroy();
    // Let WM_CLOSE destroy the Flutter view while its engine and COM are alive.
    windowManager.removeListener(this);
    await windowManager.setPreventClose(false);
    await windowManager.close();
  }
}

typedef _PreviewRow = (String, String, String, String);

class PreviewData {
  PreviewData({
    String text = '',
    this.path,
    this.revision,
    this.file = '',
    this.paired = false,
    this.fallback = const [],
    this.live = false,
    this.partial = false,
    this.comparison = false,
    this.totalSegments,
    String? originalText,
    PreviewData? previous,
  }) : _text = text,
       _originalText = originalText,
       _liveRows = previous == null
           ? null
           : (previous.file == file ? previous._liveRows : null) ?? {};

  factory PreviewData.fromEvent(Json event, PreviewData previous) {
    final live = event['type'] == 'translation_preview';
    return PreviewData(
      text: event['message'] as String? ?? '',
      path: event['source_path'] as String?,
      revision: event['revision'] as String?,
      file: event['file'] as String? ?? '',
      paired: event['paired_preview'] == true || live,
      fallback: array(event['fallback_rows']),
      live: live,
      partial: event['partial'] == true,
      comparison: event['translation_only'] == true && event['paired_preview'] == true,
      totalSegments: event['total_segments'] as int?,
      previous: live ? previous : null,
    );
  }

  // Only live translations share this bounded cache. Full SRT snapshots stay independent.
  final Map<int, (String, _PreviewRow)>? _liveRows;

  String _text;
  List<String>? _chunks;
  String get text {
    if (_chunks != null) {
      _text = _chunks!.join('\n\n');
      _chunks = null;
    }
    return _text;
  }

  final String? path;
  final String? revision;
  final String file;
  final bool paired;
  final List<dynamic> fallback;
  final bool live;
  final bool partial;
  final bool comparison;
  final int? totalSegments;
  final String? _originalText;
  bool get dirty => _originalText != null && _originalText != text;
  String get saveLabel => comparison && path == null ? '另存双语对照' : '保存字幕';
  List<_PreviewRow>? _rows;
  List<_PreviewRow> get rows => _rows ??= _parseRows();

  PreviewData withText(String value) => PreviewData(
    text: value,
    originalText: _originalText ?? text,
    path: path,
    revision: revision,
    file: file,
    paired: paired,
    fallback: fallback,
    comparison: comparison,
    live: live,
    partial: partial,
    totalSegments: value == text ? totalSegments : null,
  );

  PreviewData saved(String target, String? version) => PreviewData(
    text: text,
    path: target,
    revision: version,
    file: file,
    paired: paired,
    fallback: fallback,
    comparison: comparison,
    partial: partial,
    totalSegments: totalSegments,
  );

  void append(String block) {
    if (rows.length >= 100 || block.isEmpty) return;
    (_chunks ??= [if (_text.isNotEmpty) _text]).add(block);
    rows.addAll(PreviewData(text: block).rows.take(100 - rows.length));
  }

  // Keep the accepted timestamp widths and optional index in sync with SRT_BLOCK_RE.
  static const _time = r'\d+:\d{1,2}:\d{1,2}[,.]\d{1,3}';
  static final _timing = RegExp(
    r'^(?:(\d+)[ \t]*(?:\r\n?|\n))?[ \t]*'
    '($_time)'
    r'[ \t]*-->[ \t]*'
    '($_time)'
    r'[^\r\n]*(?:\r\n?|\n|$)',
    multiLine: true,
  );

  List<_PreviewRow> _parseRows() {
    // A translation event is a snapshot of the first 100 cues. Intermediate
    // snapshots can be superseded before this lazy getter is ever read.
    final cache = _liveRows;
    if (cache != null && text.isNotEmpty) {
      final blocks = text.split('\n\n');
      if (blocks.length <= 100) {
        final result = <_PreviewRow>[];
        for (var i = 0; i < blocks.length; i++) {
          final block = blocks[i];
          final cached = cache[i];
          if (cached != null && cached.$1 == block) {
            result.add(cached.$2);
            continue;
          }
          final match = _timing.matchAsPrefix(block);
          if (match == null) return _parseSrt();
          final row = _row(match, block.substring(match.end), i);
          cache[i] = (block, row);
          result.add(row);
        }
        return result;
      }
    }
    return _parseSrt();
  }

  List<_PreviewRow> _parseSrt() {
    final source = text.trimLeft();
    if (source.isEmpty) return [];
    final marks = _timing.allMatches(source).take(101).toList();
    if (marks.isEmpty) return [('1', '', source.trimRight(), '')];
    return List.generate(math.min(marks.length, 100), (index) {
      final mark = marks[index];
      final end = index + 1 < marks.length ? marks[index + 1].start : source.length;
      return _row(mark, source.substring(mark.end, end), index);
    });
  }

  _PreviewRow _row(Match mark, String raw, int index) {
    final body = raw.replaceAll('\r\n', '\n').replaceAll('\r', '\n').trim();
    final split = paired ? body.indexOf('\n') : -1;
    return (
      mark[1] ?? '${index + 1}',
      '${mark[2]}\n${mark[3]}',
      split < 0 ? body : body.substring(0, split),
      split < 0 ? '' : body.substring(split + 1),
    );
  }
}

class SubtitleApp extends StatelessWidget {
  const SubtitleApp({super.key, required this.state});
  final DesktopState state;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder(
    valueListenable: state._windowsReduceMotion,
    builder: (context, reduceMotion, _) => ListenableBuilder(
      listenable: state.themeUpdates,
      child: ListenableBuilder(
        listenable: state,
        builder: (_, _) => Dashboard(state: state),
      ),
      builder: (context, home) => DesktopApp(
        title: title,
        navigatorKey: state.navigator,
        messengerKey: state.messenger,
        themes: DesktopThemes(
          overrides: object(state.initial['themeOverrides']),
          accent: state.appearance.accent,
        ),
        mode: state.appearance.mode,
        reduceMotion: reduceMotion,
        home: home!,
      ),
    ),
  );
}
