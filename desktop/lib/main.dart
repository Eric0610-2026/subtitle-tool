import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:desktop_drop/desktop_drop.dart';
import 'package:file_selector/file_selector.dart';
import 'package:local_notifier/local_notifier.dart';
import 'package:material_ui/material_ui.dart';
import 'package:path/path.dart' as p;
import 'package:tray_manager/tray_manager.dart';
import 'package:window_manager/window_manager.dart';

import 'backend.dart';

part 'dashboard.dart';
part 'dialogs.dart';

const title = '本地字幕生成工具';
const easeOut = Cubic(.22, 1, .36, 1);

typedef _Appearance = ({ThemeMode mode, Color? accent});

final _hexColorPattern = RegExp(r'^#?([0-9a-fA-F]{6})$');

Color? _parseHexColor(Object? value) {
  if (value is! String) return null;
  final hex = _hexColorPattern.firstMatch(value.trim())?.group(1);
  return hex == null ? null : Color(0xff000000 | int.parse(hex, radix: 16));
}

String _formatHexColor(Color color) =>
    '#${(color.toARGB32() & 0xffffff).toRadixString(16).padLeft(6, '0').toUpperCase()}';

Duration motion(BuildContext context, int ms) =>
    MediaQuery.disableAnimationsOf(context) ? Duration.zero : Duration(milliseconds: ms);

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await windowManager.ensureInitialized();
  final state = DesktopState();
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

class DesktopState extends ChangeNotifier
    with WindowListener, TrayListener, WidgetsBindingObserver {
  final messenger = GlobalKey<ScaffoldMessengerState>();
  final navigator = GlobalKey<NavigatorState>();
  final directory = TextEditingController();
  final jobs = <Json>[];
  final selected = <String>{};
  final logs = <Json>[];
  final queueScroll = ScrollController();
  Json initial = {};
  Json settings = {};
  Json models = {};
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
  PreviewData preview = PreviewData();
  _Appearance _savedAppearance = (mode: ThemeMode.system, accent: null);
  _Appearance? _previewAppearance;

  _Appearance get appearance => _previewAppearance ?? _savedAppearance;

  bool get idle => ready && busy == null;
  bool get canChangeQueue =>
      ready && jobs.any((job) => selected.contains(job['path']) && job['active'] != true);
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
      accent: _parseHexColor(savedWindow['themeAccent']),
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
      jobs.addAll(array(initial['jobs']).map(object));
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
      status = '就绪';
      log('应用就绪');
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
      status = '启动失败';
      overallDetail = _errorText(error);
      log(overallDetail, 'ERROR');
      await backend?.close();
    }
    notifyListeners();
  }

  Future<dynamic> call(String command, [List<dynamic> args = const []]) =>
      backend!.call(command, args);

  Future<void> run(Future<void> Function() operation) async {
    try {
      await operation();
    } catch (error) {
      final message = _errorText(error);
      log(message, 'ERROR');
      toast(message);
      notifyListeners();
    }
  }

  String _errorText(Object error) =>
      error.toString().replaceFirst(RegExp(r'^(Exception|Bad state): '), '');

  void toast(String message) {
    final host = messenger.currentState;
    host?.clearSnackBars();
    host?.showSnackBar(
      SnackBar(
        content: Text(message),
        duration: const Duration(milliseconds: 4500),
        behavior: SnackBarBehavior.floating,
        width: 420,
        showCloseIcon: true,
      ),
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
    if (logs.length > limit) logs.removeRange(0, logs.length - limit);
  }

  Future<void> addPaths(List<String> paths, {bool checkDone = true}) async {
    if (paths.isEmpty) return;
    final result = object(await call('add', [paths, checkDone]));
    final message = '新增 ${result['added']} 个，跳过 ${result['skipped']} 个，无效 ${result['invalid']} 个';
    log(message);
    toast(message);
    notifyListeners();
  }

  void setPreview(PreviewData value, {bool animate = false}) {
    previewVersion++;
    preview = value;
    if (animate) previewMotion++;
  }

  Future<void> refreshModels() async {
    if (busy == 'model') return;
    models = object(await call('model_states'));
    notifyListeners();
  }

  void applyPreview(PreviewData value) {
    setPreview(value, animate: true);
    notifyListeners();
  }

  Future<void> openPreview(String path, {bool media = false}) async {
    final version = ++previewVersion;
    final result = object(await call('preview', [path, media]));
    if (version != previewVersion) return;
    setPreview(
      PreviewData(
        text: result['text'] as String? ?? '',
        path: result['path'] as String?,
        file: path,
      ),
      animate: true,
    );
    notifyListeners();
  }

  Future<String?> saveSubtitle(String text, String? path) async {
    final target =
        path ??
        (await getSaveLocation(suggestedName: '字幕.srt', acceptedTypeGroups: [srtType]))?.path;
    if (target == null) return null;
    final file = p.extension(target).isEmpty ? '$target.srt' : target;
    await call('save_preview', [file, text]);
    toast('字幕已保存');
    return file;
  }

  int _percent(dynamic value) => ((value as num?) ?? 0).round().clamp(0, 100);

  void _handle(Json event) {
    switch (event['type']) {
      case 'queue':
        jobs
          ..clear()
          ..addAll(array(event['jobs']).map(object));
        selected.retainAll(jobs.map((job) => job['path'] as String));
      case 'busy':
        busy = event['kind'] as String?;
        if (busy != null) {
          status =
              const {'pipeline': '处理中', 'model': '模型操作中', 'embed': '嵌入中', 'extract': '提取中'}[busy] ??
              '处理中';
        } else if (!const {'完成', '已停止', '有失败'}.contains(status)) {
          status = '就绪';
        }
      case 'batch':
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
        }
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
      case 'media_progress':
        overall = _percent(100 * (event['index'] as num) / math.max(1, event['total'] as num));
        overallDetail = '第 ${event['index']} / ${event['total']} 个';
      case 'counter':
        counter =
            '已转写 ${event['generated']}/${event['total']} · 已翻译 ${event['translated']}/${event['total']} · 缓存 ${event['cache']}';
      case 'current':
      case 'language':
        stageDetail = event['message'].toString();
      case 'preview_clear':
        setPreview(PreviewData());
      case 'preview_append':
        if (preview.rows.length < 100) {
          setPreview(
            PreviewData(
              text: [
                preview.text,
                event['message'].toString(),
              ].where((s) => s.isNotEmpty).join('\n\n'),
            ),
          );
        }
      case 'preview':
      case 'translation_preview':
        setPreview(
          PreviewData(
            text: event['message'] as String? ?? '',
            path: event['source_path'] as String?,
            file: event['file'] as String? ?? '',
            paired: event['paired_preview'] == true || event['type'] == 'translation_preview',
            fallback: array(event['fallback_rows']),
          ),
        );
      case 'output_path':
        output = event['path'] as String?;
      case 'model_progress':
        modelDetail = event['message'].toString();
      case 'models':
        models = object(event['states']);
        modelDetail = '';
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
        if (busy == 'model') modelDetail = event['message'].toString();
      case 'done':
        status = event['stopped'] == true
            ? '已停止'
            : event['failed'] == true
            ? '有失败'
            : '完成';
        if (status == '完成') overall = 100;
        showStageMotion = false;
        overallDetail = event['message'].toString();
        final duration = event['elapsed'];
        log(
          duration == null
              ? overallDetail
              : '$overallDetail · 耗时 $duration · ${event['files']} 个文件',
          status == '有失败' ? 'WARNING' : 'INFO',
        );
        unawaited(_notify(title, overallDetail));
      case 'error':
        status = '有失败';
        showStageMotion = false;
        overallDetail = event['message'].toString();
        log(overallDetail, 'ERROR', event['trace'] as String? ?? '');
        if (busy == 'model') modelDetail = overallDetail;
        toast(overallDetail);
      case 'backend_closed':
        ready = false;
        busy = null;
        pause = null;
        status = '后端已退出';
        log(event['message'].toString(), 'ERROR');
    }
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
    notifyListeners();
    if (appearance.mode != previous.mode) unawaited(syncWindowBrightness());
  }

  Future<void> saveAppearance(_Appearance value) => _writeWindowState(appearance: value);

  Future<void> syncWindowBrightness() => windowManager.setBrightness(switch (appearance.mode) {
    ThemeMode.system => WidgetsBinding.instance.platformDispatcher.platformBrightness,
    ThemeMode.light => Brightness.light,
    ThemeMode.dark => Brightness.dark,
  });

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
          if (stored.accent case final accent?) 'themeAccent': _formatHexColor(accent),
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
    if (closing) return;
    closing = true;
    _windowTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    await saveWindow();
    await windowManager.hide();
    await backend?.close();
    await _events?.cancel();
    await _instance?.close();
    if (trayReady) await trayManager.destroy();
    await windowManager.destroy();
  }
}

class PreviewData {
  PreviewData({
    this.text = '',
    this.path,
    this.file = '',
    this.paired = false,
    this.fallback = const [],
  });

  final String text;
  final String? path;
  final String file;
  final bool paired;
  final List<dynamic> fallback;
  late final rows = _parseRows();

  static final _timing = RegExp(
    r'^(\d+)\s*\n(\d{1,2}:\d{2}:\d{2}[,.]\d{3})[ \t]*-->[ \t]*(\d{1,2}:\d{2}:\d{2}[,.]\d{3})[^\n]*\n?',
    multiLine: true,
  );

  List<(String, String, String, String)> _parseRows() {
    final source = text.replaceAll('\r\n', '\n').replaceAll('\r', '\n').trim();
    if (source.isEmpty) return const [];
    final marks = _timing.allMatches(source).take(101).toList();
    if (marks.isEmpty) return [('1', '', source, '')];
    return List.generate(math.min(marks.length, 100), (index) {
      final mark = marks[index];
      final body = source
          .substring(mark.end, index + 1 < marks.length ? marks[index + 1].start : source.length)
          .trim();
      final split = paired ? body.indexOf('\n') : -1;
      return (
        mark[1]!,
        '${mark[2]}\n${mark[3]}',
        split < 0 ? body : body.substring(0, split),
        split < 0 ? '' : body.substring(split + 1),
      );
    });
  }
}

class SubtitleApp extends StatelessWidget {
  const SubtitleApp({super.key, required this.state});
  final DesktopState state;

  ThemeData _theme(Brightness brightness, String name) {
    final colors = object(object(state.initial['themeOverrides'])[name]);
    Color? parse(String key) => _parseHexColor(colors[key]);

    var scheme =
        ColorScheme.fromSeed(
          seedColor: parse('accent') ?? const Color(0xff326450),
          brightness: brightness,
        ).copyWith(
          surface: parse('bg'),
          surfaceContainerLow: parse('card'),
          onSurface: parse('text'),
          onSurfaceVariant: parse('text_sec'),
          outlineVariant: parse('border'),
          error: parse('danger'),
        );
    if (state.appearance.accent case final accent?) {
      final custom = ColorScheme.fromSeed(seedColor: accent, brightness: brightness);
      scheme = scheme.copyWith(
        primary: custom.primary,
        onPrimary: custom.onPrimary,
        primaryContainer: custom.primaryContainer,
        onPrimaryContainer: custom.onPrimaryContainer,
        inversePrimary: custom.inversePrimary,
        secondary: custom.secondary,
        onSecondary: custom.onSecondary,
        secondaryContainer: custom.secondaryContainer,
        onSecondaryContainer: custom.onSecondaryContainer,
      );
    }
    return ThemeData(
      colorScheme: scheme,
      useMaterial3: true,
      fontFamily: 'Microsoft YaHei UI',
      visualDensity: VisualDensity.compact,
      inputDecorationTheme: const InputDecorationTheme(
        border: OutlineInputBorder(),
        isDense: true,
        contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 11),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: state,
    builder: (context, _) => MaterialApp(
      title: title,
      debugShowCheckedModeBanner: false,
      navigatorKey: state.navigator,
      scaffoldMessengerKey: state.messenger,
      theme: _theme(Brightness.light, 'light'),
      darkTheme: _theme(Brightness.dark, 'dark'),
      themeMode: state.appearance.mode,
      themeAnimationDuration:
          WidgetsBinding.instance.platformDispatcher.accessibilityFeatures.disableAnimations
          ? Duration.zero
          : const Duration(milliseconds: 180),
      home: Dashboard(state: state),
    ),
  );
}
