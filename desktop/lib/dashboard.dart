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

class Dashboard extends StatefulWidget {
  const Dashboard({super.key, required this.state});
  final DesktopState state;
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> {
  DesktopState get state => widget.state;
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
      body: DesktopSurface(
        child: LayoutBuilder(
          builder: (context, size) => Column(
            children: [
              DesktopHeader(
                icon: lucide.audio_lines,
                title: title,
                indicator: const _GpuMonitor(),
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
                                duration: DesktopMotion.duration(context, DesktopMotion.content),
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
                key: ValueKey(DesktopMotion.enabled(context)),
                duration: DesktopMotion.duration(context, DesktopMotion.content),
                reverseDuration: DesktopMotion.duration(context, DesktopMotion.feedback),
                transitionBuilder: fadeScale,
                child: hovered && (queue ? state.ready : state.idle)
                    ? Container(
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: scheme.surfaceContainerLow.withValues(alpha: .88),
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(width: 2, color: scheme.primary),
                        ),
                        child: DesktopEmpty(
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
          child: PageMotion(
            child: rows.isEmpty
                ? const DesktopEmpty(
                    key: ValueKey(false),
                    icon: lucide.file_text,
                    title: '暂无字幕',
                    detail: '点击队列中的文件，或拖入 SRT 字幕',
                  )
                : MotionReveal(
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
        key: ValueKey(DesktopMotion.enabled(context)),
        duration: DesktopMotion.duration(context, DesktopMotion.content),
        reverseDuration: DesktopMotion.duration(context, DesktopMotion.feedback),
        transitionBuilder: fadeScale,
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
          MotionIcon(lucide.cpu, color: Theme.of(context).colorScheme.primary, size: 17),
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
