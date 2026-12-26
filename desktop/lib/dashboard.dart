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
            FButton(
              variant: .outline,
              mainAxisSize: .min,
              onPress: () => Navigator.pop(dialog, false),
              child: const Text('取消'),
            ),
            FButton(
              mainAxisSize: .min,
              onPress: () => Navigator.pop(dialog, true),
              child: const Text('确定'),
            ),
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
    origin = sourceBox.localToGlobal(sourceBox.size.center(Offset.zero), ancestor: overlayBox);
  }
  final anchor = origin;
  return showGeneralDialog<T>(
    context: context,
    pageBuilder: (_, _, _) => liveTheme ? dialog : Theme(data: theme, child: dialog),
    barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
    barrierColor: theme.colorScheme.scrim.withValues(alpha: .38),
    transitionDuration: _Motion.duration(context, _Motion.surface),
    transitionBuilder: (context, animation, _, child) {
      final progress = _Motion.enabled(context) ? animation : kAlwaysCompleteAnimation;
      if (anchor == null) return transitions.FadeScaleTransition(animation: progress, child: child);
      final size = MediaQuery.sizeOf(context);
      final alignment = size.isEmpty
          ? Alignment.center
          : Alignment(2 * anchor.dx / size.width - 1, 2 * anchor.dy / size.height - 1);
      final eased = progress.drive(CurveTween(curve: _Motion.standard));
      return FadeTransition(
        opacity: eased,
        child: ScaleTransition(
          alignment: alignment,
          scale: eased.drive(Tween(begin: .92, end: 1.0)),
          child: child,
        ),
      );
    },
  );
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

// Keep toolbar groups together at large Windows text sizes. Document and
// queue text retain the user's full text scale.
class _ActionGroup extends StatelessWidget {
  const _ActionGroup(this.children, {this.alignment = Alignment.centerRight});
  final List<Widget> children;
  final Alignment alignment;

  @override
  Widget build(BuildContext context) => FittedBox(
    fit: BoxFit.scaleDown,
    alignment: alignment,
    child: Row(mainAxisSize: MainAxisSize.min, spacing: 5, children: children),
  );
}

class Panel extends StatelessWidget {
  const Panel({
    super.key,
    required this.title,
    required this.icon,
    this.count,
    this.unit = '',
    this.prefix = '',
    this.actions = const [],
    required this.body,
    this.footer,
  });
  final String title;
  final lucide.LucideAnimatedIconData icon;
  final int? count;
  final String unit, prefix;
  final List<Widget> actions;
  final Widget body;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Card(
      clipBehavior: Clip.antiAlias,
      margin: EdgeInsets.zero,
      color: colors.surfaceContainerLow,
      elevation: 1.5,
      shadowColor: colors.shadow.withValues(alpha: .12),
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: colors.outlineVariant.withValues(alpha: .8)),
      ),
      child: Column(
        children: [
          Container(
            constraints: const BoxConstraints(minHeight: 52),
            padding: const EdgeInsets.fromLTRB(16, 5, 10, 5),
            child: LayoutBuilder(
              builder: (context, bounds) => Row(
                children: [
                  Expanded(
                    child: _ActionGroup([
                      _MotionIcon(icon, color: colors.primary, size: 20),
                      const SizedBox(width: 9),
                      Text(
                        title,
                        style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700),
                      ),
                      if (count case final value?) ...[
                        const SizedBox(width: 8),
                        DecoratedBox(
                          decoration: BoxDecoration(
                            color: colors.primary.withValues(alpha: .09),
                            borderRadius: BorderRadius.circular(7),
                          ),
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                            child: _Count(value, prefix: prefix, suffix: unit),
                          ),
                        ),
                      ],
                    ], alignment: Alignment.centerLeft),
                  ),
                  const SizedBox(width: 6),
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: bounds.maxWidth * .6),
                    child: _ActionGroup(actions),
                  ),
                ],
              ),
            ),
          ),
          const Divider(height: 1),
          Expanded(child: body),
          if (footer != null) ...[
            const Divider(height: 1),
            Container(
              color: colors.onSurface.withValues(alpha: .018),
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              child: footer,
            ),
          ],
        ],
      ),
    );
  }
}

class _Count extends StatelessWidget {
  const _Count(this.value, {this.prefix = '', this.suffix = ''});
  final int value;
  final String prefix, suffix;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final label = '$prefix$value$suffix';
    final textStyle = theme.textTheme.labelMedium?.copyWith(
      fontWeight: FontWeight.w600,
      color: theme.colorScheme.primary,
    );
    if (!_Motion.enabled(context)) return Text(label, style: textStyle);
    return Semantics(
      label: label,
      excludeSemantics: true,
      child: AnimatedFlipCounter(
        value: value,
        prefix: prefix,
        suffix: suffix,
        textStyle: textStyle,
        duration: _Motion.content,
        curve: _Motion.settle,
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
        fx.FadeEffect(
          begin: .65,
          end: 1,
          delay: delay,
          duration: _Motion.content,
          curve: _Motion.settle,
        ),
        if (step > 0)
          fx.MoveEffect(
            begin: const Offset(0, 5),
            end: Offset.zero,
            delay: delay,
            duration: _Motion.content,
            curve: _Motion.settle,
          ),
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

  void _dialog(Widget child, {BuildContext? source}) =>
      unawaited(showMotionDialog(context, child, source: source));

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      backgroundColor: scheme.surface,
      body: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: const Alignment(-.35, .3),
            colors: [
              Color.alphaBlend(scheme.primary.withValues(alpha: .052), scheme.surface),
              scheme.surface,
            ],
          ),
        ),
        child: LayoutBuilder(
          builder: (context, size) => Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 13, 20, 10),
                child: Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: [
                            Color.lerp(scheme.primary, scheme.onPrimary, .18)!,
                            scheme.primary,
                          ],
                        ),
                        borderRadius: BorderRadius.circular(12),
                        boxShadow: [
                          BoxShadow(
                            color: scheme.primary.withValues(alpha: .17),
                            blurRadius: 10,
                            offset: const Offset(0, 3),
                          ),
                        ],
                      ),
                      child: _MotionIcon(lucide.audio_lines, color: scheme.onPrimary, size: 24),
                    ),
                    const SizedBox(width: 12),
                    Text(
                      title,
                      style: Theme.of(context).textTheme.titleLarge
                          ?.copyWith(fontWeight: FontWeight.w700, letterSpacing: .3),
                    ),
                    const SizedBox(width: 16),
                    const Expanded(child: _GpuMonitor()),
                    const SizedBox(width: 16),
                    SizedBox(height: 20, child: VerticalDivider(color: scheme.outlineVariant)),
                    const SizedBox(width: 8),
                    FilterChip(
                      label: const Text('AI 翻译'),
                      selected: state.translate,
                      selectedColor: scheme.primary.withValues(alpha: .12),
                      checkmarkColor: scheme.primary,
                      labelStyle: Theme.of(context).textTheme.labelLarge?.copyWith(
                        color: state.translate ? scheme.primary : scheme.onSurface,
                      ),
                      side: BorderSide(
                        color: state.translate ? Colors.transparent : scheme.outlineVariant,
                      ),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                      onSelected: state.idle
                          ? (value) => setState(() => state.translate = value)
                          : null,
                    ),
                    const SizedBox(width: 10),
                    Builder(
                      builder: (source) => FButton(
                        mainAxisSize: .min,
                        variant: .outline,
                        size: .md,
                        prefix: Icon(Icons.tune_rounded),
                        child: Text('更多设置'),
                        onPress: state.idle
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
                padding: const EdgeInsets.fromLTRB(20, 2, 20, 14),
                child: Row(
                  children: [
                    Text(
                      '媒体目录',
                      style: Theme.of(context).textTheme.labelLarge
                          ?.copyWith(color: scheme.onSurfaceVariant),
                    ),
                    const SizedBox(width: 11),
                    Expanded(
                      child: TextField(
                        controller: state.directory,
                        style: Theme.of(context).textTheme.bodyMedium,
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
                    FButton(
                      mainAxisSize: .min,
                      variant: .secondary,
                      size: .sm,
                      prefix: Icon(Icons.folder_outlined),
                      child: Text('浏览'),
                      onPress: state.ready ? _run(() => _directory(browse: true)) : null,
                    ),
                    FButton(
                      mainAxisSize: .min,
                      variant: .ghost,
                      size: .sm,
                      prefix: Icon(Icons.restore_rounded),
                      child: Text('默认目录'),
                      onPress: state.ready ? _run(() => _directory(useDefault: true)) : null,
                    ),
                  ],
                ),
              ),
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  child: LayoutBuilder(
                    builder: (context, bounds) {
                      final extra = math.max(0.0, MediaQuery.textScalerOf(context).scale(14) - 14);
                      final lower = (size.maxHeight < 650 ? 208 : 222) + extra * 4;
                      // At least the header, one complete row and the footer must fit.
                      final minimum = 174 + extra * 7 + 12 + lower;
                      return SingleChildScrollView(
                        primary: false,
                        child: SizedBox(
                          height: math.max(minimum, bounds.maxHeight),
                          child: Column(
                            children: [
                              Expanded(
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
                                height: lower,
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
                      );
                    },
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Container(
                decoration: BoxDecoration(
                  color: scheme.surfaceContainerLow,
                  border: Border(
                    top: BorderSide(color: scheme.outlineVariant.withValues(alpha: .75)),
                  ),
                ),
                padding: const EdgeInsets.fromLTRB(20, 10, 20, 11),
                child: ListenableBuilder(
                  listenable: state.queue.hasJobs,
                  builder: (_, _) => _entrance(
                    0,
                    Row(
                      children: [
                        Expanded(
                          child: _ActionGroup([
                            FButton(
                              mainAxisSize: .min,
                              variant: .primary,
                              size: .lg,
                              prefix: Icon(Icons.play_arrow_rounded),
                              child: Text('开始处理'),
                              onPress: state.idle && state.queue.hasJobs.value
                                  ? _run(() async {
                                      await state.call('start_processing', [
                                        state.translate,
                                        false,
                                        state.queue.unchecked,
                                      ]);
                                    })
                                  : null,
                            ),
                            FButton(
                              mainAxisSize: .min,
                              variant: .secondary,
                              size: .md,
                              prefix: TweenAnimationBuilder<double>(
                                tween: Tween(end: state.hold == 'running' ? 1 : 0),
                                duration: _Motion.duration(context, _Motion.content),
                                builder: (_, progress, _) => AnimatedIcon(
                                  icon: AnimatedIcons.play_pause,
                                  progress: AlwaysStoppedAnimation(progress),
                                  size: 16,
                                ),
                              ),
                              child: Text(state.hold == 'running' ? '暂停' : '继续'),
                              onPress: state.canPause
                                  ? _run(() async {
                                      await state.call('set_paused', [state.hold == 'running']);
                                    })
                                  : null,
                            ),
                            FButton(
                              mainAxisSize: .min,
                              variant: .destructive,
                              size: .md,
                              prefix: Icon(Icons.stop_rounded),
                              child: Text('停止'),
                              onPress: state.ready && state.busy != null ? _run(_stop) : null,
                            ),
                            FButton(
                              mainAxisSize: .min,
                              variant: .ghost,
                              size: .md,
                              prefix: Icon(Icons.refresh_rounded),
                              child: Text('重试'),
                              onPress: state.idle && state.queue.hasJobs.value
                                  ? _run(() async {
                                      await state.call('start_processing', [
                                        state.translate,
                                        true,
                                        state.queue.unchecked,
                                      ]);
                                    })
                                  : null,
                            ),
                            Builder(
                              builder: (source) => Tooltip(
                                message: state.busy == 'pipeline'
                                    ? '请先停止处理，再纠正识别语言'
                                    : '为勾选的文件指定语言并从头转写',
                                child: FButton(
                                  mainAxisSize: .min,
                                  variant: .outline,
                                  size: .md,
                                  prefix: Icon(Icons.record_voice_over_outlined),
                                  child: Text('纠正语言'),
                                  onPress: state.idle && state.queue.hasJobs.value
                                      ? _run(() => _correctLanguage(source))
                                      : null,
                                ),
                              ),
                            ),
                          ], alignment: Alignment.centerLeft),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: _ActionGroup([
                            Builder(
                              builder: (source) => FButton(
                                mainAxisSize: .min,
                                variant: .outline,
                                size: .md,
                                prefix: Icon(Icons.memory_rounded),
                                child: Text('本地模型管理'),
                                onPress: state.ready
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
                            Builder(
                              builder: (source) => FButton(
                                mainAxisSize: .min,
                                variant: .outline,
                                size: .md,
                                prefix: Icon(Icons.input_rounded),
                                child: Text('嵌入字幕'),
                                onPress: state.idle
                                    ? () => _dialog(
                                        MediaDialog(state: state, embed: true),
                                        source: source,
                                      )
                                    : null,
                              ),
                            ),
                            Builder(
                              builder: (source) => FButton(
                                mainAxisSize: .min,
                                variant: .outline,
                                size: .md,
                                prefix: Icon(Icons.output_rounded),
                                child: Text('提取字幕'),
                                onPress: state.idle
                                    ? () => _dialog(
                                        MediaDialog(state: state, embed: false),
                                        source: source,
                                      )
                                    : null,
                              ),
                            ),
                          ]),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          ),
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

  Future<void> _correctLanguage(BuildContext source) async {
    final paths = [
      for (final job in state.queue.jobs)
        if (job['ignored'] != true && state.queue.selected.contains(job['path']))
          job['path'] as String,
    ];
    final language = await showMotionDialog<String>(
      context,
      _CorrectionDialog(count: paths.length, languages: object(state.initial['languages'])),
      source: source,
    );
    if (!mounted || language == null) return;
    await state.call('start_processing', [
      state.translate,
      false,
      state.queue.unchecked,
      {'language': language, 'paths': paths},
    ]);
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
        builder: (context, hovered, child) => Stack(
          fit: StackFit.expand,
          children: [
            child!,
            IgnorePointer(
              child: AnimatedSwitcher(
                key: ValueKey(_Motion.enabled(context)),
                duration: _Motion.duration(context, _Motion.content),
                reverseDuration: _Motion.duration(context, _Motion.feedback),
                transitionBuilder: _fadeScale,
                child: hovered && (queue ? state.ready : state.idle)
                    ? Container(
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: scheme.surfaceContainerLow.withValues(alpha: .88),
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(width: 2, color: scheme.primary),
                        ),
                        child: _Empty(
                          icon: queue ? lucide.folder_input : lucide.file_check,
                          title: queue ? '松开以添加到队列' : '松开以打开字幕',
                          detail: queue ? '支持视频、音频和文件夹' : '仅打开第一个 SRT 文件',
                        ),
                      )
                    : const SizedBox.shrink(),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _queue(_JobQueue queue) => _drop(
    true,
    Panel(
      title: '待处理文件',
      icon: lucide.layers,
      count: queue.jobs.length,
      actions: [
        FButton(
          mainAxisSize: .min,
          variant: .secondary,
          size: .sm,
          prefix: Icon(Icons.add),
          child: Text('添加文件'),
          onPress: state.ready ? _run(() async => state.addPaths(await pickMedia(state))) : null,
        ),
        FButton(
          mainAxisSize: .min,
          variant: .outline,
          size: .sm,
          prefix: Icon(Icons.create_new_folder_outlined),
          child: Text('添加文件夹'),
          onPress: state.ready ? _run(() => _directory(browse: true)) : null,
        ),
      ],
      body: _QueueList(state: state),
      footer: ListenableBuilder(
        listenable: queue.selectionUpdates,
        builder: (_, _) => Row(
          children: [
            Flexible(
              flex: 5,
              child: _ActionGroup([
                FButton(
                  mainAxisSize: .min,
                  variant: .ghost,
                  size: .sm,
                  child: Text(
                    queue.selected.length == queue.jobs.length && queue.jobs.isNotEmpty
                        ? '取消全选'
                        : '全选',
                  ),
                  onPress: state.ready && queue.jobs.isNotEmpty ? queue.toggleAll : null,
                ),
                FButton(
                  mainAxisSize: .min,
                  variant: .ghost,
                  size: .sm,
                  prefix: Icon(Icons.visibility_off_outlined),
                  child: Text('切换忽略'),
                  onPress: state.ready && queue.canChangeSelection
                      ? _run(() async {
                          await state.call('change_queue', ['ignore', queue.selected.toList()]);
                        })
                      : null,
                ),
                FButton(
                  mainAxisSize: .min,
                  variant: .ghost,
                  size: .sm,
                  prefix: Icon(Icons.remove_circle_outline_rounded),
                  child: Text('移除'),
                  onPress: state.ready && queue.canChangeSelection
                      ? _run(() async {
                          await state.call('change_queue', ['remove', queue.selected.toList()]);
                        })
                      : null,
                ),
                FButton(
                  mainAxisSize: .min,
                  variant: .ghost,
                  size: .sm,
                  prefix: Icon(Icons.delete_outline_rounded),
                  child: Text('清空'),
                  onPress: state.ready && queue.hasInactive
                      ? _run(() async {
                          final pending = queue.jobs
                              .where((job) => job['active'] != true)
                              .map((job) => job['path'])
                              .toList();
                          if (await ask(context, '清空待处理队列？', '正在处理的文件和确认期间新加入的文件会保留。')) {
                            await state.call('change_queue', ['remove', pending]);
                          }
                        })
                      : null,
                ),
              ], alignment: Alignment.centerLeft),
            ),
            if (queue.selected.isNotEmpty)
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 6),
                  child: FittedBox(
                    alignment: Alignment.centerRight,
                    fit: BoxFit.scaleDown,
                    child: Text(
                      '选中 ${queue.selected.length} 项',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ),
                ),
              ),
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
        icon: lucide.scan_text,
        count: rows.isEmpty ? null : rows.length,
        prefix: rows.length == 100 ? '前 ' : '',
        unit: ' 段',
        actions: [
          FButton(
            mainAxisSize: .min,
            variant: .ghost,
            size: .sm,
            prefix: Icon(Icons.file_open_outlined),
            child: Text('打开 SRT'),
            onPress: state.idle ? _pickSrt : null,
          ),
          Builder(
            builder: (source) => FButton(
              mainAxisSize: .min,
              variant: .secondary,
              size: .sm,
              prefix: Icon(Icons.edit_note_rounded),
              child: Text('分页编辑'),
              onPress: canEdit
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
            builder: (source) => FButton(
              mainAxisSize: .min,
              variant: .ghost,
              size: .sm,
              prefix: Icon(Icons.fact_check_outlined),
              child: Text('字幕质检'),
              onPress: canEdit
                  ? () => unawaited(
                      showMotionDialog(
                        context,
                        EditorDialog(state: state, source: preview, checkOnOpen: true),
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
                    icon: lucide.file_text,
                    title: '暂无字幕',
                    detail: '点击队列中的文件，或拖入 SRT 字幕',
                  )
                : _MotionReveal(
                    key: const ValueKey(true),
                    trigger: state.previewMotion,
                    child: Column(
                      children: [
                        _SubtitleRow(('#', '起止时间', '原文', '译文'), preview.paired, header: true),
                        const Divider(height: 1),
                        Expanded(
                          child: ListView.separated(
                            controller: _previewScroll,
                            itemCount: rows.length,
                            separatorBuilder: (_, _) => const Divider(height: 1),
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
                child: Text(
                  filename.isEmpty ? '' : basename(filename),
                  style: Theme.of(context).textTheme.bodySmall,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
            Builder(
              builder: (source) => FButton(
                mainAxisSize: .min,
                variant: .ghost,
                size: .sm,
                prefix: Icon(Icons.schedule_rounded),
                child: Text('时间偏移'),
                onPress: canEdit
                    ? _run(() async {
                        final version = state.previewVersion;
                        final offset = await readOffset(context, source: source);
                        if (offset == null) return;
                        final result = await state.analyze(
                          preview.text,
                          fields: const ['text'],
                          offset: offset,
                        );
                        if (!mounted || state.preview != preview || version != state.previewVersion)
                          return;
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
            ),
            FButton(
              mainAxisSize: .min,
              variant: .secondary,
              size: .sm,
              prefix: Icon(Icons.save_outlined),
              child: Text('保存字幕'),
              onPress: canEdit
                  ? _run(() async {
                      final version = state.previewVersion;
                      final path = await state.saveSubtitle(preview.text, preview.path);
                      if (path == null ||
                          !mounted ||
                          state.preview != preview ||
                          version != state.previewVersion)
                        return;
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
    icon: lucide.activity,
    actions: [
      AnimatedSwitcher(
        key: ValueKey(_Motion.enabled(context)),
        duration: _Motion.duration(context, _Motion.content),
        reverseDuration: _Motion.duration(context, _Motion.feedback),
        transitionBuilder: _fadeScale,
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

  Widget _meter(
    String label,
    int pct,
    String detail, {
    required bool animate,
    Object? completion,
  }) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Row(
        children: [
          Expanded(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                color: Theme.of(context).colorScheme.onSurface,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          Text(
            '$pct%',
            style: Theme.of(context).textTheme.bodyMedium?.copyWith(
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
      icon: lucide.align_left,
      actions: [
        Builder(
          builder: (source) => FButton(
            mainAxisSize: .min,
            variant: .ghost,
            size: .sm,
            prefix: Icon(Icons.task_alt_rounded),
            child: Text('处理结果'),
            onPress: state.results.isEmpty
                ? null
                : () => _dialog(ResultsDialog(state.results), source: source),
          ),
        ),
        FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          prefix: Icon(Icons.folder_open_rounded),
          child: Text('定位输出'),
          onPress: state.output != null ? _run(_reveal) : null,
        ),
        FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          prefix: Icon(Icons.file_download_outlined),
          child: Text('导出日志'),
          onPress: state.logs.isNotEmpty ? _run(_exportLogs) : null,
        ),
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

class _ProgressBarState extends State<_ProgressBar> {
  bool _sweeping = false;
  int _reset = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_Motion.enabled(context)) {
      _sweeping = false;
      _reset++;
    }
  }

  @override
  void didUpdateWidget(_ProgressBar oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.completion != oldWidget.completion) {
      _sweeping = widget.completion != null && _Motion.enabled(context);
    }
    // Reset even if the pause and the last progress event share a frame.
    if (widget.percent < oldWidget.percent || (!widget.animate && oldWidget.animate)) _reset++;
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    const radius = BorderRadius.all(Radius.circular(5));
    final fill = DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: radius,
        gradient: LinearGradient(
          colors: [colors.primary, Color.lerp(colors.primary, colors.surfaceContainerLow, .19)!],
        ),
      ),
    );
    return Semantics(
      value: '${widget.percent}%',
      child: Container(
        height: 7,
        width: double.infinity,
        decoration: BoxDecoration(
          color: colors.onSurface.withValues(alpha: .085),
          borderRadius: radius,
        ),
        child: AnimatedFractionallySizedBox(
          key: ValueKey(_reset),
          alignment: Alignment.centerLeft,
          widthFactor: widget.percent / 100,
          duration: widget.animate ? _Motion.duration(context, _Motion.progress) : Duration.zero,
          curve: _Motion.settle,
          child: _sweeping
              ? fx.Animate(
                  key: ObjectKey(widget.completion),
                  effects: const [
                    fx.ShimmerEffect(
                      duration: _Motion.sweep,
                      color: Color(0x66ffffff),
                      size: .5,
                      padding: 0,
                    ),
                  ],
                  onComplete: (_) {
                    if (mounted) setState(() => _sweeping = false);
                  },
                  child: fill,
                )
              : fill,
        ),
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty({super.key, required this.icon, required this.title, required this.detail});
  final lucide.LucideAnimatedIconData icon;
  final String title, detail;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final tint = colors.primary;
    return LayoutBuilder(
      builder: (context, constraints) {
        final compact = constraints.maxHeight < 205;
        final side = compact ? 46.0 : 66.0;
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(8),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox.square(
                    dimension: side,
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        Transform.rotate(
                          angle: -.17,
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(side * .28),
                              color: tint.withValues(alpha: .105),
                            ),
                          ),
                        ),
                        Transform.rotate(
                          angle: .10,
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              gradient: LinearGradient(
                                begin: Alignment.topLeft,
                                end: Alignment.bottomRight,
                                colors: [
                                  colors.surfaceContainerLow,
                                  Color.alphaBlend(
                                    tint.withValues(alpha: .09),
                                    colors.surfaceContainerLow,
                                  ),
                                ],
                              ),
                              border: Border.all(color: tint.withValues(alpha: .22)),
                              borderRadius: BorderRadius.circular(side * .26),
                              boxShadow: [
                                BoxShadow(
                                  color: tint.withValues(alpha: .08),
                                  offset: const Offset(0, 4),
                                  blurRadius: 12,
                                ),
                              ],
                            ),
                          ),
                        ),
                        Center(
                          child: _MotionIcon(icon, color: tint, size: side * .55),
                        ),
                      ],
                    ),
                  ),
                  SizedBox(height: compact ? 10 : 18),
                  Text(
                    title,
                    style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    detail,
                    style: theme.textTheme.bodySmall?.copyWith(color: colors.onSurfaceVariant),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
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
      final tool = p.join(
        Platform.environment['SystemRoot'] ?? r'C:\Windows',
        'System32',
        'nvidia-smi.exe',
      );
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
      final code = await proc.exitCode.timeout(
        const Duration(seconds: 4),
        onTimeout: () {
          proc.kill();
          return -1;
        },
      );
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
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _MotionIcon(lucide.cpu, color: Theme.of(context).colorScheme.primary, size: 17),
          const SizedBox(width: 7),
          Flexible(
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
        ],
      ),
    ),
  );
}
