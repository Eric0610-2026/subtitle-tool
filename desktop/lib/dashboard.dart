part of 'main.dart';

const srtType = XTypeGroup(label: 'SRT 字幕', extensions: ['srt']);
const logType = XTypeGroup(label: '文本文件', extensions: ['txt']);
String basename(String value) => p.basename(value);

Future<List<String>> pickMedia(DesktopState state, {bool video = false, bool multi = true}) async {
  final groups = [
    XTypeGroup(
      label: video ? '视频' : '视频和音频',
      extensions: state.extensions(video ? 'videos' : 'media'),
    ),
  ];
  final directory = state.directory.text.trim();
  if (multi) {
    return (await openFiles(
      acceptedTypeGroups: groups,
      initialDirectory: directory.isEmpty ? null : directory,
    )).map((file) => file.path).toList();
  }
  final file = await openFile(
    acceptedTypeGroups: groups,
    initialDirectory: directory.isEmpty ? null : directory,
  );
  return [if (file != null) file.path];
}

Future<bool> ask(BuildContext context, String title, [String? detail]) async =>
    await showMotionDialog<bool>(
      context,
      Builder(
        builder: (dialog) => AlertDialog(
          title: Text(title),
          content: detail == null ? null : Text(detail),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('取消')),
            FilledButton(onPressed: () => Navigator.pop(dialog, true), child: const Text('确定')),
          ],
        ),
      ),
    ) ??
    false;

Future<T?> showMotionDialog<T>(
  BuildContext context,
  Widget dialog, {
  bool liveTheme = false,
  BuildContext? source,
}) {
  final theme = Theme.of(context);
  final navigator = Navigator.of(context, rootNavigator: true);
  Offset? origin;
  final sourceBox = source?.findRenderObject();
  final overlayBox = navigator.overlay?.context.findRenderObject();
  if (sourceBox is RenderBox &&
      sourceBox.attached &&
      sourceBox.hasSize &&
      overlayBox is RenderBox &&
      overlayBox.attached &&
      overlayBox.hasSize) {
    origin = sourceBox.localToGlobal(
      sourceBox.size.center(Offset.zero),
      ancestor: overlayBox,
    );
  }
  return navigator.push<T>(
    _MotionDialogRoute<T>(
      origin: origin,
      pageBuilder: (context, _, _) =>
          liveTheme ? dialog : Theme(data: theme, child: dialog),
      barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
      barrierColor: theme.colorScheme.scrim.withValues(alpha: .43),
      transitionDuration: _Motion.duration(context, _Motion.surface),
    ),
  );
}

class _MotionDialogRoute<T> extends RawDialogRoute<T> {
  _MotionDialogRoute({
    required this.origin,
    required super.pageBuilder,
    required super.barrierLabel,
    required super.barrierColor,
    required super.transitionDuration,
  }) : super(barrierDismissible: false);

  final Offset? origin;

  @override
  Duration get reverseTransitionDuration =>
      transitionDuration == Duration.zero ? Duration.zero : _Motion.content;

  @override
  Curve get barrierCurve => _Motion.standard;

  @override
  Widget buildTransitions(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) {
    if (!_Motion.enabled(context)) return child;
    final size = MediaQuery.sizeOf(context);
    final anchor = origin;
    // Scale around the triggering control. One transform handles scale and travel.
    final alignment = anchor == null || size.isEmpty
        ? const Alignment(0, .55)
        : Alignment(2 * anchor.dx / size.width - 1, 2 * anchor.dy / size.height - 1);
    return FadeTransition(
      opacity: animation.drive(CurveTween(curve: const Interval(0, .82, curve: _Motion.standard))),
      child: ScaleTransition(
        alignment: alignment,
        scale: animation
            .drive(CurveTween(curve: _Motion.standard))
            .drive(Tween(begin: anchor == null ? .975 : .92, end: 1.0)),
        child: child,
      ),
    );
  }
}

class PressButton extends StatefulWidget {
  const PressButton(
    this.label, {
    super.key,
    this.action,
    this.icon,
    this.pauseIcon,
    this.filled = false,
    this.quiet = false,
  });
  final String label;
  final VoidCallback? action;
  final IconData? icon;
  final bool? pauseIcon;
  final bool filled, quiet;

  @override
  State<PressButton> createState() => _PressButtonState();
}

class _PressButtonState extends State<PressButton> {
  final _pressed = ValueNotifier(false);

  @override
  void didUpdateWidget(PressButton oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.action == null) _pressed.value = false;
  }

  @override
  void dispose() {
    _pressed.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final motion = _Motion.enabled(context);
    final pause = widget.pauseIcon;
    final label = widget.icon == null && pause == null
        ? Text(widget.label)
        : Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (pause != null)
                TweenAnimationBuilder<double>(
                  tween: Tween(end: pause ? 1 : 0),
                  duration: motion ? _Motion.content : Duration.zero,
                  curve: _Motion.standard,
                  builder: (_, value, _) => AnimatedIcon(
                    icon: AnimatedIcons.play_pause,
                    progress: AlwaysStoppedAnimation(motion ? value : (pause ? 1 : 0)),
                    size: 16,
                  ),
                )
              else
                Icon(widget.icon, size: 16),
              const SizedBox(width: 7),
              Text(widget.label),
            ],
          );
    // Keep the same button, padding and icon state when switching between pause and play.
    final button = widget.filled
        ? FilledButton(onPressed: widget.action, child: label)
        : widget.quiet && pause == null
        ? TextButton(
            onPressed: widget.action,
            style: MediaQuery.textScalerOf(context).scale(14) > 17
                ? TextButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 6))
                : null,
            child: label,
          )
        : FilledButton.tonal(
            onPressed: widget.action,
            style: widget.quiet
                ? FilledButton.styleFrom(
                    backgroundColor: Colors.transparent,
                    disabledBackgroundColor: Colors.transparent,
                    foregroundColor: Theme.of(context).colorScheme.primary,
                    elevation: 0,
                  )
                : null,
            child: label,
          );
    return Listener(
      onPointerDown: widget.action == null || !motion ? null : (_) => _pressed.value = true,
      onPointerUp: (_) => _pressed.value = false,
      onPointerCancel: (_) => _pressed.value = false,
      child: ValueListenableBuilder(
        valueListenable: _pressed,
        child: button,
        builder: (_, pressed, child) => AnimatedScale(
          duration: motion ? _Motion.feedback : Duration.zero,
          curve: pressed ? Curves.easeOut : Curves.easeOutBack,
          scale: pressed && motion ? .98 : 1,
          child: child,
        ),
      ),
    );
  }
}

class _SelectMenu<T> extends StatefulWidget {
  const _SelectMenu({
    required this.value,
    required this.options,
    required this.onChanged,
    this.label,
    this.width,
  });

  final T? value;
  final Map<T, String> options;
  final ValueChanged<T> onChanged;
  final String? label;
  final double? width;

  @override
  State<_SelectMenu<T>> createState() => _SelectMenuState<T>();
}

class _SelectMenuState<T> extends State<_SelectMenu<T>> {
  final _focus = FocusNode();
  bool _open = false;

  @override
  void dispose() {
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final label = widget.label;
    return SizedBox(
      width: widget.width ?? double.infinity,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final menuWidth = constraints.maxWidth.clamp(148.0, 300.0).toDouble();
          return MenuAnchor(
            animated: _Motion.enabled(context),
            onAnimationStatusChanged: (status) {
              final open = status.isForwardOrCompleted;
              if (mounted && open != _open) setState(() => _open = open);
            },
            childFocusNode: _focus,
            semanticLabel: label,
            alignmentOffset: const Offset(0, 5),
            clipBehavior: Clip.antiAlias,
            crossAxisUnconstrained: false,
            style: MenuStyle(
              alignment: AlignmentDirectional.bottomStart,
              backgroundColor: WidgetStatePropertyAll(colors.surfaceContainerHigh),
              surfaceTintColor: const WidgetStatePropertyAll(Colors.transparent),
              shadowColor: WidgetStatePropertyAll(colors.shadow.withValues(alpha: .24)),
              elevation: const WidgetStatePropertyAll(6),
              padding: const WidgetStatePropertyAll(EdgeInsets.all(5)),
              minimumSize: WidgetStatePropertyAll(Size(menuWidth, 0)),
              maximumSize: WidgetStatePropertyAll(Size(menuWidth, 306)),
              shape: WidgetStatePropertyAll(
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(13)),
              ),
              side: WidgetStatePropertyAll(BorderSide(color: colors.outlineVariant)),
              visualDensity: VisualDensity.standard,
            ),
            menuChildren: [
              for (final entry in widget.options.entries)
                MenuItemButton(
                  style: ButtonStyle(
                    foregroundColor: WidgetStatePropertyAll(
                      entry.key == widget.value ? colors.onSecondaryContainer : colors.onSurface,
                    ),
                    backgroundColor: WidgetStatePropertyAll(
                      entry.key == widget.value ? colors.secondaryContainer : Colors.transparent,
                    ),
                    minimumSize: WidgetStatePropertyAll(Size(menuWidth - 10, 35)),
                    padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 10)),
                    shape: WidgetStatePropertyAll(
                      RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    visualDensity: VisualDensity.standard,
                  ),
                  trailingIcon: entry.key == widget.value
                      ? const Icon(Icons.check_rounded, size: 16)
                      : null,
                  onPressed: () => widget.onChanged(entry.key),
                  child: Semantics(
                    selected: entry.key == widget.value,
                    child: Text(entry.value, maxLines: 1, overflow: TextOverflow.ellipsis),
                  ),
                ),
            ],
            builder: (context, controller, _) => OutlinedButton(
              focusNode: _focus,
              style: OutlinedButton.styleFrom(
                foregroundColor: colors.onSurface,
                backgroundColor: colors.surfaceContainerLow,
                minimumSize: Size.fromHeight(label == null ? 35 : 48),
                padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5),
                side: BorderSide(color: colors.outlineVariant),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              onPressed: () => controller.isOpen ? controller.close() : controller.open(),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (label != null)
                          Text(
                            label,
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                            ),
                          ),
                        Text(
                          widget.options[widget.value] ?? '请选择',
                          style: theme.textTheme.bodyMedium,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 5),
                  AnimatedRotation(
                    turns: _open ? .5 : 0,
                    duration: _Motion.duration(context, _Motion.content),
                    curve: _Motion.settle,
                    child: Icon(
                      Icons.expand_more_rounded,
                      size: 18,
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

class Panel extends StatelessWidget {
  const Panel({
    super.key,
    required this.title,
    this.hint,
    this.actions = const [],
    required this.body,
    this.footer,
  });
  final String title;
  final String? hint;
  final List<Widget> actions;
  final Widget body;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      clipBehavior: Clip.antiAlias,
      margin: EdgeInsets.zero,
      color: theme.colorScheme.surfaceContainerLow,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: theme.colorScheme.outlineVariant.withValues(alpha: .75)),
      ),
      child: Column(
        children: [
          Container(
            constraints: const BoxConstraints(minHeight: 50),
            padding: const EdgeInsets.fromLTRB(15, 5, 10, 5),
            child: Row(
              children: [
                Text(
                  title,
                  style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700),
                ),
                if (hint case final label? when label.isNotEmpty) ...[
                  const SizedBox(width: 7),
                  Expanded(
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      alignment: Alignment.centerLeft,
                      child: Text(
                        label,
                        maxLines: 1,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                  ),
                ] else
                  const Spacer(),
                ...actions,
              ],
            ),
          ),
          const Divider(height: 1),
          Expanded(child: body),
          if (footer != null) ...[
            const Divider(height: 1),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
              child: footer,
            ),
          ],
        ],
      ),
    );
  }
}

class Dashboard extends StatefulWidget {
  const Dashboard({super.key, required this.state});
  final DesktopState state;
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> {
  DesktopState get state => widget.state;
  bool _skipEntrance = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_Motion.enabled(context)) _skipEntrance = true;
  }

  Widget _entrance(int step, Widget child) {
    final delay = _Motion.stagger * step;
    return fx.Animate(
      autoPlay: !_skipEntrance,
      value: _skipEntrance ? 1 : null,
      effects: [
        fx.FadeEffect(begin: .65, end: 1, delay: delay, duration: _Motion.content, curve: _Motion.settle),
        if (step > 0)
          fx.MoveEffect(begin: const Offset(0, 5), end: Offset.zero, delay: delay,
              duration: _Motion.content, curve: _Motion.settle),
      ],
      child: child,
    );
  }

  final _previewScroll = ScrollController();
  final _logScroll = ScrollController();
  Json? _latestLog;
  final _queueHover = ValueNotifier(false);
  final _previewHover = ValueNotifier(false);
  String _lastPreviewFile = '';
  final _previewLines = <int, _SubtitleRow>{};

  @override
  void dispose() {
    _queueHover.dispose();
    _previewHover.dispose();
    _previewScroll.dispose();
    _logScroll.dispose();
    super.dispose();
  }

  Future<void> _directory({bool browse = false, bool useDefault = false}) async {
    final current = state.directory.text.trim();
    final path = useDefault
        ? (state.settings['default_video_dir'] as String? ?? '')
        : browse
        ? await getDirectoryPath(initialDirectory: current.isEmpty ? null : current)
        : current;
    if (path == null || path.isEmpty) return;
    state.directory.text = path;
    await state.addPaths([path]);
  }

  void _pickSrt() => unawaited(
    state.run(() async {
      final file = await openFile(
        acceptedTypeGroups: [srtType],
        initialDirectory: state.directory.text.isEmpty ? null : state.directory.text,
      );
      if (file != null) await state.openPreview(file.path);
    }),
  );

  Future<void> _reveal() async {
    final path = state.output;
    if (path == null || !p.isAbsolute(path)) return;
    final exists = await FileSystemEntity.type(path) != FileSystemEntityType.notFound;
    await Process.start(
      'explorer.exe',
      exists ? ['/select,', path] : [p.dirname(path)],
      mode: ProcessStartMode.detached,
    );
  }

  Future<void> _exportLogs() async {
    final date = DateTime.now().toIso8601String().substring(0, 10);
    final location = await getSaveLocation(
      suggestedName: 'subtitle-log-$date.txt',
      acceptedTypeGroups: [logType],
    );
    if (location == null) return;
    await File(location.path).writeAsString(
      state.logs
          .map(
            (entry) =>
                '${entry['time']} [${entry['level']}] ${entry['message']}${entry['trace'] == '' ? '' : '\n${entry['trace']}'}',
          )
          .join('\n'),
    );
    state.toast('日志已导出');
  }

  VoidCallback _run(Future<void> Function() callback) =>
      () => unawaited(state.run(callback));

  void _dialog(Widget child) => unawaited(showMotionDialog(context, child));

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      backgroundColor: scheme.surface,
      body: LayoutBuilder(
        builder: (context, size) => Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 10, 20, 8),
              child: Row(
                children: [
                  Container(
                    padding: const EdgeInsets.all(9),
                    decoration: BoxDecoration(
                      color: scheme.primaryContainer,
                      borderRadius: BorderRadius.circular(13),
                    ),
                    child: Icon(
                      Icons.subtitles_outlined,
                      color: scheme.onPrimaryContainer,
                      size: 21,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Text(
                    title,
                    style: Theme.of(context).textTheme.titleLarge
                        ?.copyWith(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(width: 16),
                  const Expanded(child: _GpuMonitor()),
                  const SizedBox(width: 12),
                  Checkbox(
                    value: state.translate,
                    onChanged: state.idle
                        ? (value) => setState(() => state.translate = value!)
                        : null,
                  ),
                  const Text('AI 翻译'),
                  const SizedBox(width: 16),
                  Builder(
                    builder: (source) => PressButton(
                      '更多设置',
                      icon: Icons.settings_outlined,
                      action: state.idle
                          ? () => unawaited(
                              showMotionDialog(
                                context,
                                SettingsDialog(state: state),
                                liveTheme: true,
                                source: source,
                              ),
                            )
                          : null,
                    ),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 3, 20, 12),
              child: Row(
                children: [
                  const Text('视频目录'),
                  const SizedBox(width: 11),
                  Expanded(
                    child: TextField(
                      controller: state.directory,
                      enabled: state.ready,
                      onSubmitted: (_) => unawaited(state.run(_directory)),
                      decoration: InputDecoration(
                        hintText: '选择目录，或输入路径后按回车',
                        prefixIcon: const Icon(Icons.folder_open_rounded, size: 19),
                        filled: true,
                        fillColor: scheme.surfaceContainerLow,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  PressButton(
                    '浏览',
                    action: state.ready ? _run(() => _directory(browse: true)) : null,
                  ),
                  PressButton(
                    '默认目录',
                    quiet: true,
                    action: state.ready ? _run(() => _directory(useDefault: true)) : null,
                  ),
                ],
              ),
            ),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20),
                child: Column(
                  children: [
                    Expanded(
                      flex: 3,
                      child: Row(
                        children: [
                          _panel(state.queue, () => _queue(state.queue), step: 1),
                          const SizedBox(width: 12),
                          _panel(state.previewUpdates, _preview, step: 2),
                        ],
                      ),
                    ),
                    const SizedBox(height: 12),
                    SizedBox(
                      height:
                          (size.maxHeight < 650 ? 208 : 222) +
                          (MediaQuery.textScalerOf(context).scale(14) - 14).clamp(0.0, 7.0) * 4,
                      child: Row(
                        children: [
                          _panel(state.progressUpdates, _progress),
                          const SizedBox(width: 12),
                          _panel(state.logUpdates, _logs),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 8, 20, 10),
              child: ListenableBuilder(
                listenable: state.queue.hasJobs,
                builder: (_, _) => _entrance(0, Row(
                  children: [
                    PressButton(
                      '开始处理',
                      icon: Icons.play_arrow_rounded,
                      filled: true,
                      action: state.idle && state.queue.hasJobs.value
                          ? _run(() async {
                              await state.call('start_processing', [state.translate, false, state.queue.unchecked]);
                            })
                          : null,
                    ),
                    const SizedBox(width: 6),
                    PressButton(
                      state.hold == 'running' ? '暂停' : '继续',
                      pauseIcon: state.hold == 'running',
                      quiet: state.hold == 'running',
                      action: state.canPause
                          ? _run(() async {
                              await state.call('set_paused', [state.hold == 'running']);
                            })
                          : null,
                    ),
                    PressButton(
                      '停止',
                      quiet: true,
                      action: state.ready && state.busy != null ? _run(_stop) : null,
                    ),
                    PressButton(
                      '重试',
                      quiet: true,
                      action: state.idle && state.queue.hasJobs.value
                          ? _run(() async {
                              await state.call('start_processing', [state.translate, true, state.queue.unchecked]);
                            })
                          : null,
                    ),
                    const Spacer(),
                    Builder(
                      builder: (source) => PressButton(
                        '本地模型管理',
                        quiet: true,
                        action: state.ready
                            ? () => unawaited(
                                showMotionDialog(
                                  context,
                                  ModelsDialog(state: state),
                                  source: source,
                                ),
                              )
                            : null,
                      ),
                    ),
                    PressButton(
                      '嵌入字幕',
                      quiet: true,
                      action: state.idle
                          ? () => _dialog(MediaDialog(state: state, embed: true))
                          : null,
                    ),
                    PressButton(
                      '提取字幕',
                      quiet: true,
                      action: state.idle
                          ? () => _dialog(MediaDialog(state: state, embed: false))
                          : null,
                    ),
                  ],
                )),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _panel(Listenable updates, Widget Function() buildPanel, {int? step}) {
    final panel = RepaintBoundary(
      child: ListenableBuilder(listenable: updates, builder: (_, _) => buildPanel()),
    );
    return Expanded(child: step == null ? panel : _entrance(step, panel));
  }

  Future<void> _stop() async {
    if (await ask(context, '停止当前任务？', '已写入的检查点会保留。')) await state.call('stop');
  }

  Widget _drop(bool queue, Widget child) {
    final scheme = Theme.of(context).colorScheme;
    final hover = queue ? _queueHover : _previewHover;
    return DropTarget(
      onDragEntered: (_) {
        if (queue ? state.ready : state.idle) hover.value = true;
      },
      onDragExited: (_) => hover.value = false,
      onDragDone: (details) {
        hover.value = false;
        if (!state.ready) return;
        final paths = details.files.map((file) => file.path).toList();
        if (queue) {
          unawaited(state.run(() => state.addPaths(paths, checkDone: false)));
        } else if (state.idle) {
          final path = paths.where((path) => p.extension(path).toLowerCase() == '.srt').firstOrNull;
          if (path != null) unawaited(state.run(() => state.openPreview(path)));
        }
      },
      child: ValueListenableBuilder(
        valueListenable: hover,
        child: child,
        builder: (context, hovered, child) => AnimatedContainer(
          duration: _Motion.duration(context, _Motion.feedback),
          curve: _Motion.standard,
          foregroundDecoration: BoxDecoration(
            color: scheme.primary.withValues(alpha: hovered ? .06 : 0),
            border: Border.all(width: 2, color: scheme.primary.withValues(alpha: hovered ? .85 : 0)),
            borderRadius: BorderRadius.circular(16),
          ),
          child: child,
        ),
      ),
    );
  }

  Widget _queue(_JobQueue queue) => _drop(
    true,
    Panel(
      title: '待处理文件',
      hint: '${queue.jobs.length} 个',
      actions: [
        PressButton(
          '添加文件',
          icon: Icons.add,
          action: state.ready ? _run(() async => state.addPaths(await pickMedia(state))) : null,
        ),
        PressButton(
          '添加文件夹',
          quiet: true,
          action: state.ready ? _run(() => _directory(browse: true)) : null,
        ),
      ],
      body: _QueueList(state: state),
      footer: ListenableBuilder(
        listenable: queue.selectionUpdates,
        builder: (_, _) => Row(
          children: [
            PressButton(
              queue.selected.length == queue.jobs.length && queue.jobs.isNotEmpty ? '取消全选' : '全选',
              quiet: true,
              action: state.ready && queue.jobs.isNotEmpty ? queue.toggleAll : null,
            ),
            PressButton(
              '切换忽略',
              quiet: true,
              action: state.ready && queue.canChangeSelection
                  ? _run(() async {
                      await state.call('change_queue', ['ignore', queue.selected.toList()]);
                    })
                  : null,
            ),
            PressButton(
              '移除',
              quiet: true,
              action: state.ready && queue.canChangeSelection
                  ? _run(() async {
                      await state.call('change_queue', ['remove', queue.selected.toList()]);
                    })
                  : null,
            ),
            PressButton(
              '清空',
              quiet: true,
              action: state.ready && queue.hasInactive
                  ? _run(() async {
                      if (await ask(context, '清空待处理队列？', '正在处理的文件会保留在队列中。')) {
                        await state.call('change_queue', [
                          'remove',
                          queue.jobs.map((job) => job['path']).toList(),
                        ]);
                      }
                    })
                  : null,
            ),
            const Spacer(),
            if (queue.selected.isNotEmpty) Text('选中 ${queue.selected.length} 项'),
          ],
        ),
      ),
    ),
  );

  Widget _previewLine(int index, _PreviewRow row, bool paired) {
    // Reuse unchanged selectable cells across live snapshots (at most 100 cues).
    final cached = _previewLines[index];
    if (cached != null && cached.row == row && cached.paired == paired) return cached;
    return _previewLines[index] = _SubtitleRow(row, paired);
  }

  Widget _preview() {
    final preview = state.preview;
    if (_lastPreviewFile != preview.file) {
      _lastPreviewFile = preview.file;
      _previewLines.clear();
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _previewScroll.hasClients) _previewScroll.jumpTo(0);
      });
    }
    final rows = preview.rows;
    if (rows.isEmpty) _previewLines.clear();
    final canEdit = state.idle && rows.isNotEmpty;
    final filename = preview.path ?? preview.file;
    return _drop(
      false,
      Panel(
        title: '字幕预览',
        hint: rows.isEmpty
            ? null
            : rows.length == 100
            ? '前 100 段'
            : '${rows.length} 段',
        actions: [
          PressButton(
            '打开 SRT',
            quiet: true,
            action: state.idle ? _pickSrt : null,
          ),
          Builder(
            builder: (source) => PressButton(
              '分页编辑',
              quiet: true,
              action: canEdit
                  ? () => unawaited(
                      showMotionDialog(
                        context,
                        EditorDialog(state: state, source: preview),
                        source: source,
                      ),
                    )
                  : null,
            ),
          ),
          Builder(
            builder: (source) => PressButton(
              '字幕质检',
              quiet: true,
              action: canEdit
                  ? () => unawaited(
                      showMotionDialog(
                        context,
                        EditorDialog(
                          state: state,
                          source: preview,
                          checkOnOpen: true,
                        ),
                        source: source,
                      ),
                    )
                  : null,
            ),
          ),
        ],
        body: ClipRect(
          child: _PageMotion(
            child: rows.isEmpty
                ? const _Empty(
                    key: ValueKey(false),
                    icon: Icons.subtitles_outlined,
                    title: '暂无字幕',
                    detail: '选中队列文件，或打开、拖入 SRT 字幕',
                  )
                : _MotionReveal(
                    key: const ValueKey(true),
                    trigger: state.previewMotion,
                    child: Column(
                      children: [
                        _SubtitleRow(
                          ('#', '起止时间', '原文', '译文'),
                          preview.paired,
                          header: true,
                        ),
                        const Divider(height: 1),
                        Expanded(
                          child: ListView.separated(
                            controller: _previewScroll,
                            itemCount: rows.length,
                            separatorBuilder: (_, _) =>
                                const Divider(height: 1),
                            itemBuilder: (_, index) =>
                                _previewLine(index, rows[index], preview.paired),
                          ),
                        ),
                      ],
                    ),
                  ),
          ),
        ),
        footer: Row(
          children: [
            Expanded(
              child: Tooltip(
                message: filename,
                child: Text(basename(filename), overflow: TextOverflow.ellipsis),
              ),
            ),
            PressButton(
              '时间偏移',
              quiet: true,
              action: canEdit
                  ? _run(() async {
                      final version = state.previewVersion;
                      final offset = await readOffset(context);
                      if (offset == null) return;
                      final result = await state.analyze(
                        preview.text,
                        fields: const ['text'],
                        offset: offset,
                      );
                      if (!mounted || state.preview != preview || version != state.previewVersion) return;
                      state.setPreview(
                        PreviewData(
                          text: result['text'] as String,
                          path: preview.path,
                          paired: preview.paired,
                          file: preview.file,
                          fallback: preview.fallback,
                        ),
                        animate: true,
                      );
                    })
                  : null,
            ),
            PressButton(
              '保存字幕',
              quiet: true,
              action: canEdit
                  ? _run(() async {
                      final version = state.previewVersion;
                      final path = await state.saveSubtitle(preview.text, preview.path);
                      if (path == null || !mounted || state.preview != preview || version != state.previewVersion) return;
                      state.setPreview(
                        PreviewData(
                          text: preview.text,
                          path: path,
                          file: preview.file,
                          paired: preview.paired,
                          fallback: preview.fallback,
                        ),
                      );
                    })
                  : null,
            ),
          ],
        ),
      ),
    );
  }

  Widget _progress() => Panel(
    title: '处理进度',
    actions: [
      AnimatedSwitcher(
        key: ValueKey(_Motion.enabled(context)),
        duration: _Motion.duration(context, _Motion.content),
        reverseDuration: _Motion.duration(context, _Motion.feedback),
        switchInCurve: _Motion.standard,
        switchOutCurve: _Motion.standard.flipped,
        layoutBuilder: (current, previous) => Stack(
          alignment: Alignment.centerRight,
          children: [
            for (final child in previous) ExcludeSemantics(child: IgnorePointer(child: child)),
            if (current != null) current,
          ],
        ),
        child: _StatusLabel(key: ValueKey(state.displayStatus), text: state.displayStatus),
      ),
    ],
    body: SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(15, 10, 15, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _meter(
            '总进度',
            state.overall,
            switch (state.hold) {
              'pending' => '等待当前步骤结束，可点击继续取消暂停',
              'paused' => '已保留当前进度，点击继续恢复处理',
              _ => state.overallDetail,
            },
            completion: state.completion,
            animate: state.overall > 0 && !{'有失败', '已停止'}.contains(state.status),
          ),
          const SizedBox(height: 10),
          _meter(
            state.stage,
            state.stagePercent,
            state.stageDetail,
            animate: state.showStageMotion,
          ),
          const SizedBox(height: 8),
          if (state.counter.isNotEmpty)
            Text(
              state.counter,
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
        ],
      ),
    ),
  );

  Widget _meter(String label, int pct, String detail, {required bool animate, Object? completion}) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Row(
        children: [
          Expanded(child: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis)),
          Text(
            '$pct%',
            style: TextStyle(
              fontFeatures: const [FontFeature.tabularFigures()],
              fontWeight: FontWeight.w600,
              color: Theme.of(context).colorScheme.primary,
            ),
          ),
        ],
      ),
      const SizedBox(height: 5),
      RepaintBoundary(
        child: _ProgressBar(
          key: ValueKey(label),
          percent: pct,
          completion: completion,
          animate: animate && state.hold != 'paused',
        ),
      ),
      const SizedBox(height: 4),
      Tooltip(
        message: detail,
        child: Text(
          detail,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: Theme.of(context).textTheme.bodySmall
              ?.copyWith(color: Theme.of(context).colorScheme.onSurfaceVariant),
        ),
      ),
    ],
  );

  Widget _logs() {
    final latest = state.logs.lastOrNull;
    if (!identical(latest, _latestLog)) {
      _latestLog = latest;
      if (_logScroll.hasClients && _logScroll.position.extentAfter <= 24) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && _logScroll.hasClients) {
            _logScroll.jumpTo(_logScroll.position.maxScrollExtent);
          }
        });
      }
    }
    return Panel(
      title: '运行日志',
      actions: [
        PressButton(
          '处理结果',
          quiet: true,
          action: state.results.isEmpty ? null : () => _dialog(ResultsDialog(state.results)),
        ),
        PressButton('定位输出', quiet: true, action: state.output != null ? _run(_reveal) : null),
        PressButton('导出日志', quiet: true, action: state.logs.isNotEmpty ? _run(_exportLogs) : null),
      ],
      body: ListView.builder(
        controller: _logScroll,
        padding: const EdgeInsets.fromLTRB(12, 6, 12, 8),
        itemCount: state.logs.length,
        itemBuilder: (context, index) {
          final entry = state.logs.elementAt(index);
          final theme = Theme.of(context);
          final colors = theme.colorScheme;
          final (icon, color) = switch (entry['level']) {
            'ERROR' => (Icons.error_outline_rounded, colors.error),
            'WARNING' => (
              Icons.warning_amber_rounded,
              theme.brightness == Brightness.dark
                  ? const Color(0xffffc776)
                  : const Color(0xff905000),
            ),
            _ => (null, colors.onSurface),
          };
          return Padding(
            key: ObjectKey(entry),
            padding: const EdgeInsets.symmetric(vertical: 3),
            child: Tooltip(
              message: entry['trace'].toString(),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  SizedBox(
                    width: 21,
                    child: icon == null
                        ? null
                        : Align(
                            alignment: Alignment.centerLeft,
                            child: Icon(
                              icon,
                              size: 16,
                              color: color,
                              semanticLabel: entry['level'] == 'ERROR' ? '错误' : '警告',
                            ),
                          ),
                  ),
                  Expanded(
                    child: SelectableText.rich(
                      TextSpan(
                        style: theme.textTheme.bodySmall?.copyWith(color: color, height: 1.45),
                        children: [
                          TextSpan(
                            text: "${entry['time']}   ",
                            style: TextStyle(
                              color: colors.onSurfaceVariant,
                              fontFeatures: const [FontFeature.tabularFigures()],
                            ),
                          ),
                          TextSpan(text: entry['message'].toString()),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

class _StatusLabel extends StatelessWidget {
  const _StatusLabel({super.key, required this.text});
  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final error = const {'启动失败', '后端已退出', '有失败'}.contains(text);
    final icon = switch (text) {
      '已暂停' || '正在暂停' => Icons.pause_circle_outline_rounded,
      '已停止' => Icons.stop_circle_outlined,
      '完成' => Icons.check_circle_outline_rounded,
      '就绪' => Icons.check_rounded,
      _ => error ? Icons.error_outline_rounded : Icons.timelapse_rounded,
    };
    final color = error
        ? colors.error
        : text == '已停止'
        ? colors.onSurfaceVariant
        : colors.primary;
    return SizedBox(
      height: 40,
      child: Center(
        child: DecoratedBox(
          decoration: BoxDecoration(
            color: color.withValues(alpha: .10),
            borderRadius: BorderRadius.circular(9),
          ),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(icon, size: 16, color: color),
                const SizedBox(width: 5),
                Text(text, style: theme.textTheme.labelMedium?.copyWith(color: color)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _SubtitleRow extends StatelessWidget {
  const _SubtitleRow(this.row, this.paired, {this.header = false});
  final _PreviewRow row;
  final bool paired, header;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final style = header
        ? theme.textTheme.labelMedium?.copyWith(fontWeight: FontWeight.w700)
        : theme.textTheme.bodySmall?.copyWith(height: 1.45);
    final timeStyle = header
        ? style
        : style?.copyWith(
            color: colors.onSurfaceVariant,
            fontFamily: 'Consolas',
            fontFeatures: const [FontFeature.tabularFigures()],
          );
    final unit = MediaQuery.textScalerOf(context).scale(12).clamp(12.0, 17.0);
    Widget body(String text) =>
        header ? Text(text, style: style) : SelectableText(text, style: style);
    return Container(
      color: header ? colors.primary.withValues(alpha: .05) : null,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 2.6 * unit,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              alignment: Alignment.topLeft,
              child: Text(row.$1, style: timeStyle),
            ),
          ),
          SizedBox(
            width: 7.6 * unit,
            child: Padding(
              padding: const EdgeInsets.only(right: 8),
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.topLeft,
                child: Text(row.$2, style: timeStyle, softWrap: false),
              ),
            ),
          ),
          Expanded(child: body(row.$3)),
          if (paired) ...[const SizedBox(width: 9), Expanded(child: body(row.$4))],
        ],
      ),
    );
  }
}

class _ProgressBar extends StatefulWidget {
  const _ProgressBar({super.key, required this.percent, required this.animate, this.completion});
  final Object? completion;
  final int percent;
  final bool animate;

  @override
  State<_ProgressBar> createState() => _ProgressBarState();
}

class _ProgressBarState extends State<_ProgressBar> with TickerProviderStateMixin {
  late final _sweep = AnimationController(vsync: this, duration: _Motion.sweep, value: 1);
  late final _value = AnimationController(vsync: this, value: widget.percent / 100);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_Motion.enabled(context)) {
      _value.value = widget.percent / 100;
      _sweep.value = 1;
    }
  }

  @override
  void didUpdateWidget(_ProgressBar oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.completion != oldWidget.completion) {
      if (widget.completion != null && _Motion.enabled(context)) {
        _sweep.forward(from: 0);
      } else {
        _sweep.value = 1;
      }
    }
    // Compare rendered snapshots too: multiple backend events can share one frame.
    final target = widget.percent / 100;
    if (!widget.animate || !_Motion.enabled(context) || widget.percent < oldWidget.percent) {
      _value.value = target;
    } else if (widget.percent != oldWidget.percent) {
      _value.animateTo(target, duration: _Motion.progress, curve: Curves.easeOutCubic);
    }
  }

  @override
  void dispose() {
    _sweep.dispose();
    _value.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    animation: Listenable.merge([_value, _sweep]),
    builder: (_, _) => Stack(
      children: [
        LinearProgressIndicator(
          value: _value.value,
          backgroundColor: Theme.of(context).colorScheme.onSurface.withValues(alpha: .09),
          semanticsValue: '${widget.percent}%',
          minHeight: 6,
          borderRadius: BorderRadius.circular(5),
        ),
        if (!_sweep.isCompleted)
          Positioned.fill(
            child: FractionallySizedBox(
              alignment: Alignment.centerLeft,
              widthFactor: _value.value,
              child: DecoratedBox(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(5),
                  gradient: LinearGradient(
                    begin: Alignment(_sweep.value * 2.8 - 1.8, 0),
                    end: Alignment(_sweep.value * 2.8 - 1, 0),
                    colors: const [Color(0x00ffffff), Color(0x38ffffff), Color(0x00ffffff)],
                  ),
                ),
              ),
            ),
          ),
      ],
    ),
  );
}

class _Empty extends StatelessWidget {
  const _Empty({
    super.key,
    required this.icon,
    required this.title,
    required this.detail,
  });
  final IconData icon;
  final String title, detail;

  @override
  Widget build(BuildContext context) => Center(
    child: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, color: Theme.of(context).colorScheme.primary, size: 32),
        const SizedBox(height: 9),
        Text(title, style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 6),
        Text(
          detail,
          style: Theme.of(context).textTheme.bodySmall
              ?.copyWith(color: Theme.of(context).colorScheme.onSurfaceVariant),
        ),
      ],
    ),
  );
}

class _GpuMonitor extends StatefulWidget {
  const _GpuMonitor();

  @override
  State<_GpuMonitor> createState() => _GpuMonitorState();
}

class _GpuMonitorState extends State<_GpuMonitor> with WidgetsBindingObserver {
  Timer? _timer;
  Process? _process;
  bool _hidden = false;
  bool _sampling = false;
  String _label = 'GPU 检测中';
  String _detail = '正在读取 NVIDIA GPU 状态';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _hidden = WidgetsBinding.instance.lifecycleState == AppLifecycleState.hidden;
    unawaited(_sample());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final hidden = state == AppLifecycleState.hidden || state == AppLifecycleState.paused;
    if (_hidden == hidden) return;
    _hidden = hidden;
    _timer?.cancel();
    if (!hidden) unawaited(_sample());
  }

  Future<void> _sample() async {
    if (_hidden || _sampling) return;
    _sampling = true;
    var available = false;
    var label = 'GPU 暂不可用';
    var detail = '未检测到可用的 NVIDIA GPU 或 nvidia-smi';
    try {
      final tool = p.join(Platform.environment['SystemRoot'] ?? r'C:\Windows', 'System32', 'nvidia-smi.exe');
      final proc = await Process.start(tool, [
        '--query-gpu=name,utilization.gpu,memory.used,memory.total',
        '--format=csv,noheader,nounits',
      ]);
      _process = proc;
      if (!mounted) {
        proc.kill();
        return;
      }
      final output = proc.stdout.transform(const Utf8Decoder(allowMalformed: true)).join();
      unawaited(proc.stderr.drain<void>());
      final code = await proc.exitCode.timeout(const Duration(seconds: 4), onTimeout: () {
        proc.kill();
        return -1;
      });
      final lines = const LineSplitter().convert(await output);
      final devices = <String>[];
      if (code == 0) {
        for (final line in lines) {
          final fields = line.split(',').map((s) => s.trim()).toList();
          if (fields.length != 4) continue;
          final load = int.tryParse(fields[1]);
          final used = int.tryParse(fields[2]);
          final total = int.tryParse(fields[3]);
          if (load == null || used == null || total == null) continue;
          final value = 'GPU $load%   ·   显存 $used / $total MiB';
          if (devices.isEmpty) label = value;
          devices.add('${fields.first}  ·  $value');
        }
      }
      if (devices.isNotEmpty) {
        available = true;
        detail = devices.join('\n');
      }
    } on Exception {
      // 监控不可用不影响字幕任务。
    } finally {
      _process = null;
      _sampling = false;
    }
    if (!mounted || _hidden) return;
    if (_label != label || _detail != detail) {
      setState(() {
        _label = label;
        _detail = detail;
      });
    }
    _timer = Timer(Duration(seconds: available ? 3 : 30), _sample);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _process?.kill();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Align(
    alignment: Alignment.centerRight,
    child: Tooltip(
      message: _detail,
      child: Text(
        _label,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: Theme.of(context).textTheme.bodySmall?.copyWith(
          color: Theme.of(context).colorScheme.onSurfaceVariant,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      ),
    ),
  );
}
