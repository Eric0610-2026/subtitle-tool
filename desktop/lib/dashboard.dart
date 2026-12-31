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
    await choice<bool>(
      context,
      title,
      detail,
      choices: const {'取消': false, '确定': true},
      primary: '确定',
      dismissible: false,
    ) ??
    false;

class Dashboard extends StatefulWidget {
  const Dashboard({super.key, required this.state});
  final DesktopState state;
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> {
  DesktopState get state => widget.state;
  final _logScroll = ScrollController();
  Json? _latestLog;
  final _queueHover = ValueNotifier(false);
  final _previewHover = ValueNotifier(false);

  @override
  void dispose() {
    _queueHover.dispose();
    _previewHover.dispose();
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
      body: DesktopSurface(
        child: LayoutBuilder(
          builder: (context, size) => Column(
            children: [
              DesktopHeader(
                icon: lucide.audio_lines,
                title: title,
                indicator: _GpuMonitor(state),
                actions: [
                  FilterChip(
                    label: const Text('AI 翻译'),
                    selected: state.translate,
                    selectedColor: scheme.primary.withValues(alpha: .12),
                    checkmarkColor: scheme.primary,
                    labelStyle: Theme.of(context).textTheme.labelLarge
                        ?.copyWith(color: state.translate ? scheme.primary : scheme.onSurface),
                    side: BorderSide(
                      color: state.translate ? Colors.transparent : scheme.outlineVariant,
                    ),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                    onSelected: state.idle
                        ? (value) => setState(() => state.translate = value)
                        : null,
                  ),
                  const SizedBox(width: 5),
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
              DesktopFooter(
                child: ListenableBuilder(
                  listenable: state.queue.hasJobs,
                  builder: (_, _) => PanelEntrance(
                    step: 0,
                    child: Row(
                      children: [
                        Expanded(
                          child: ActionGroup([
                            FButton(
                              mainAxisSize: .min,
                              variant: .primary,
                              size: .lg,
                              prefix: Icon(Icons.play_arrow_rounded),
                              child: Text('开始处理'),
                              onPress: state.idle && state.queue.hasJobs.value
                                  ? _run(() => state.startProcessing())
                                  : null,
                            ),
                            FButton(
                              mainAxisSize: .min,
                              variant: .secondary,
                              size: .md,
                              prefix: MotionPlayPause(pause: state.hold == 'running'),
                              child: MotionLabel(
                                Text(
                                  state.hold == 'running' ? '暂停' : '继续',
                                  key: ValueKey(state.hold == 'running'),
                                ),
                              ),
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
                                  ? _run(() => state.startProcessing(retry: true))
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
                          child: ActionGroup([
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
    return Expanded(
      child: step == null ? panel : PanelEntrance(step: step, child: panel),
    );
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
    await state.startProcessing(correction: {'language': language, 'paths': paths});
  }

  Future<void> _stop() async {
    if (await ask(context, '停止当前任务？', '已写入的检查点会保留。')) await state.call('stop');
  }

  Widget _drop(bool queue, Widget child) {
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
              child: _dropHint(context, queue, hovered && (queue ? state.ready : state.idle)),
            ),
          ],
        ),
      ),
    );
  }

  // Keep the outline on the real target, even when a drag crosses back and
  // forth between the queue and preview. Only the prompt moves inside it.
  Widget _dropHint(BuildContext context, bool queue, bool visible) {
    final scheme = Theme.of(context).colorScheme;
    final motion = DesktopMotion.enabled(context);
    return TweenAnimationBuilder<double>(
      key: ValueKey(motion),
      tween: Tween(end: visible ? 1 : 0),
      duration: motion ? DesktopMotion.feedback : Duration.zero,
      curve: DesktopMotion.settle,
      builder: (_, opacity, child) => opacity == 0
          ? const SizedBox.shrink()
          : ExcludeSemantics(
              excluding: !visible,
              child: Opacity(opacity: opacity, child: child),
            ),
      child: Container(
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: scheme.surfaceContainerLow.withValues(alpha: .88),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(width: 2, color: scheme.primary),
        ),
        child: MotionReveal(
          onMount: true,
          offset: const Offset(0, 7),
          child: DesktopEmpty(
            icon: queue ? lucide.folder_input : lucide.file_check,
            title: queue ? '松开以添加到队列' : '松开以打开字幕',
            detail: queue ? '支持视频、音频和文件夹' : '仅打开第一个 SRT 文件',
          ),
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
              child: ActionGroup([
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
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 6),
                child: FittedBox(
                  alignment: Alignment.centerRight,
                  fit: BoxFit.scaleDown,
                  child: MotionLabel(
                    queue.selected.isEmpty
                        ? const SizedBox.shrink()
                        : DesktopCount(queue.selected.length, prefix: '选中 ', suffix: ' 项'),
                    alignment: Alignment.centerRight,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    ),
  );

  Widget _preview() {
    final preview = state.preview;
    final rows = preview.rows;
    final canEdit = state.idle && rows.isNotEmpty && !preview.live;
    final filename = preview.path ?? preview.file;
    final total = preview.totalSegments;
    final label = [
      if (preview.live) '仅实时预览',
      if (preview.partial) '部分稿',
      if (preview.dirty) '未保存',
      if (filename.isNotEmpty) basename(filename),
    ].join(' · ');
    return _drop(
      false,
      Panel(
        title: '字幕预览',
        icon: lucide.scan_text,
        count: rows.isEmpty ? null : rows.length,
        prefix: rows.length == 100 && total == null ? '前 ' : '',
        unit: total != null && total > rows.length ? ' / $total 段' : ' 段',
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
          child: PageMotion(
            child: rows.isEmpty
                ? const DesktopEmpty(
                    key: ValueKey(false),
                    icon: lucide.file_text,
                    title: '暂无字幕',
                    detail: '点击队列中的文件，或拖入 SRT 字幕',
                  )
                : _PreviewTable(
                    key: ValueKey((state.previewSession, preview.file)),
                    preview: preview,
                    revision: state.previewMotion,
                  ),
          ),
        ),
        footer: Row(
          children: [
            Expanded(
              child: Tooltip(
                message: preview.live ? '实时片段只供查看，尚无完整稿可保存。' : filename,
                child: MotionLabel(
                  Text(
                    label,
                    key: ValueKey(label),
                    style: Theme.of(context).textTheme.bodySmall,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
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
                        state.setPreview(preview.withText(result['text'] as String), animate: true);
                      })
                    : null,
              ),
            ),
            FButton(
              mainAxisSize: .min,
              variant: .secondary,
              size: .sm,
              prefix: Icon(Icons.save_outlined),
              child: Text(preview.saveLabel),
              onPress: canEdit
                  ? _run(() async {
                      final version = state.previewVersion;
                      final saved = await state.saveSubtitle(preview);
                      if (saved == null ||
                          !mounted ||
                          state.preview != preview ||
                          version != state.previewVersion)
                        return;
                      state.setPreview(saved);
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
      MotionLabel(
        _StatusLabel(key: ValueKey(state.displayStatus), text: state.displayStatus),
        alignment: Alignment.centerRight,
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
            child: MotionLabel(
              Text(
                label,
                key: ValueKey(label),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                  color: Theme.of(context).colorScheme.onSurface,
                  fontWeight: FontWeight.w600,
                ),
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
        child: DesktopProgress(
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
    return DesktopStatus(text: text, icon: icon, color: color);
  }
}

/// Keep the leaving file at its own scroll offset. Live updates and edits
/// within a file reuse its selectable cells and never remount the list.
class _PreviewTable extends StatefulWidget {
  const _PreviewTable({super.key, required this.preview, required this.revision});
  final PreviewData preview;
  final int revision;

  @override
  State<_PreviewTable> createState() => _PreviewTableState();
}

class _PreviewTableState extends State<_PreviewTable> {
  final _scroll = ScrollController(keepScrollOffset: false);
  final _lines = <int, _SubtitleRow>{};

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final rows = widget.preview.rows;
    final paired = widget.preview.paired;
    final live = widget.preview.live;
    return MotionReveal(
      trigger: widget.revision,
      child: Column(
        children: [
          _SubtitleRow(('#', '起止时间', '原文', '译文'), paired, header: true),
          const Divider(height: 1),
          Expanded(
            child: ListView.separated(
              controller: _scroll,
              itemCount: rows.length,
              separatorBuilder: (_, _) => const Divider(height: 1),
              itemBuilder: (_, index) {
                final row = rows[index];
                final cached = _lines[index];
                if (cached != null &&
                    cached.row == row &&
                    cached.paired == paired &&
                    cached.live == live) {
                  return cached;
                }
                return _lines[index] = _SubtitleRow(row, paired, live: live);
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _SubtitleRow extends StatelessWidget {
  const _SubtitleRow(this.row, this.paired, {this.header = false, this.live = false});
  final _PreviewRow row;
  final bool paired, header, live;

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
          if (paired) ...[
            const SizedBox(width: 9),
            Expanded(
              child: header
                  ? body(row.$4)
                  : _TranslationCell(text: row.$4, live: live, child: body(row.$4)),
            ),
          ],
        ],
      ),
    );
  }
}

// A translation snapshot can contain a hundred cues. Only a change to a
// mounted cell receives a wash of colour. Scrolling never replays old updates.
class _TranslationCell extends StatefulWidget {
  const _TranslationCell({required this.text, required this.live, required this.child});
  final String text;
  final bool live;
  final Widget child;

  @override
  State<_TranslationCell> createState() => _TranslationCellState();
}

class _TranslationCellState extends State<_TranslationCell> with SingleTickerProviderStateMixin {
  // A static SRT, including very long files, needs no animation controllers.
  AnimationController? _ink;
  bool get _animate => widget.live && DesktopMotion.active(context);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_animate) _ink?.value = 1;
  }

  @override
  void didUpdateWidget(_TranslationCell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_animate || widget.text.isEmpty) {
      _ink?.value = 1;
    } else if (oldWidget.text != widget.text) {
      _ink ??= AnimationController(vsync: this, duration: const Duration(milliseconds: 540));
      _ink!.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _ink?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final tint = Theme.of(context).colorScheme.primary;
    return Stack(
      fit: StackFit.passthrough,
      clipBehavior: Clip.none,
      children: [
        if (_ink case final ink?)
          Positioned.fill(
            left: -3,
            right: -3,
            top: -2,
            bottom: -2,
            child: IgnorePointer(
              child: AnimatedBuilder(
                animation: ink,
                builder: (_, _) {
                  if (ink.isCompleted) return const SizedBox.shrink();
                  final fade = const Interval(.14, 1, curve: Curves.easeInOut).transform(ink.value);
                  return DecoratedBox(
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.circular(4),
                      gradient: LinearGradient(
                        begin: AlignmentDirectional.centerStart,
                        end: AlignmentDirectional.centerEnd,
                        colors: [
                          tint.withValues(alpha: .15 * (1 - fade)),
                          tint.withValues(alpha: 0),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
          ),
        widget.child,
      ],
    );
  }
}

class _GpuMonitor extends StatelessWidget {
  const _GpuMonitor(this.state);
  final DesktopState state;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder<Json>(
    valueListenable: state.hardware,
    builder: (context, reading, _) {
      final devices = array(reading['devices']).map(object).toList();
      final cpu = reading['cpu'] as num?;
      final watts = reading['watts'] as num?;
      final source = reading['source'];
      String power(num value) => '${value.toStringAsFixed(1)} W';
      String usage(Json device) {
        final load = int.tryParse('${device['load']}');
        final used = int.tryParse('${device['used']}');
        final total = int.tryParse('${device['total']}');
        return [
          load == null ? 'GPU —' : 'GPU $load%',
          if (used != null && total != null) '显存 $used / $total MiB',
        ].join('   ·   ');
      }

      final gpu = devices.isNotEmpty ? usage(devices.first) : 'GPU 暂不可用';
      final label = watts == null ? '功耗暂不可用' : power(watts);
      final detail = [
        for (final device in devices)
          [
            device['name'],
            usage(device),
            if (device['watts'] case final num value) power(value),
          ].join('  ·  '),
        if (cpu != null) 'CPU 封装  ${power(cpu)}',
        if (watts != null) '$source  $label  ·  含其他程序用电',
        if (source == '系统电表') '监测范围取决于设备的电表。',
        if (watts != null && source != '系统电表' && source != '电池放电')
          '仅统计可读取的部件，不含屏幕等其他用电。',
        if (watts == null) '未读取到有效功率，任务可继续运行。',
      ].join('\n');
      final theme = Theme.of(context);
      return Align(
        alignment: Alignment.centerRight,
        child: Tooltip(
          message: reading.isEmpty ? '正在读取硬件状态' : detail,
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                MotionIcon(lucide.cpu, color: theme.colorScheme.primary, size: 17),
                const SizedBox(width: 7),
                Text(
                  reading.isEmpty ? 'GPU 检测中' : gpu,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                if (reading.isNotEmpty) ...[
                  const SizedBox(width: 16),
                  Icon(Icons.bolt_rounded, size: 17, color: theme.colorScheme.primary),
                  const SizedBox(width: 3),
                  Text(
                    label,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurface,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      );
    },
  );
}
