part of 'main.dart';

class DialogFrame extends StatelessWidget {
  const DialogFrame({
    super.key,
    required this.title,
    required this.body,
    this.actions = const [],
    this.width = 680,
    this.dismiss = true,
    this.icon,
  });
  final String title;
  final Widget body;
  final List<Widget> actions;
  final double width;
  final bool dismiss;
  final lucide.LucideAnimatedIconData? icon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Dialog(
      backgroundColor: colors.surfaceContainerLow,
      insetAnimationDuration: _Motion.duration(context, _Motion.feedback),
      insetAnimationCurve: _Motion.standard,
      insetPadding: const EdgeInsets.all(28),
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: BorderSide(color: colors.outlineVariant.withValues(alpha: .68)),
      ),
      child: SizedBox(
        width: width,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(18, 11, 8, 10),
              child: Row(
                children: [
                  if (icon case final icon?) ...[
                    Container(
                      padding: const EdgeInsets.all(6),
                      decoration: BoxDecoration(
                        color: colors.primary.withValues(alpha: .10),
                        borderRadius: BorderRadius.circular(9),
                      ),
                      child: _MotionIcon(icon, color: colors.primary, size: 18),
                    ),
                    const SizedBox(width: 10),
                  ],
                  Expanded(
                    child: Text(
                      title,
                      style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  if (dismiss)
                    FButton.icon(
                      variant: .ghost,
                      size: .sm,
                      onPress: () => Navigator.maybePop(context),
                      semanticsLabel: '关闭',
                      semanticsTooltip: '关闭',
                      child: const Icon(Icons.close, size: 18),
                    ),
                ],
              ),
            ),
            const Divider(height: 1),
            Flexible(
              child: Padding(padding: const EdgeInsets.all(16), child: body),
            ),
            if (actions.isNotEmpty) ...[
              const Divider(height: 1),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                child: OverflowBar(alignment: MainAxisAlignment.end, spacing: 5, children: actions),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

Future<double?> readOffset(BuildContext context, {BuildContext? source}) =>
    showMotionDialog<double>(context, const _OffsetDialog(), source: source);

class _OffsetDialog extends StatefulWidget {
  const _OffsetDialog();
  @override
  State<_OffsetDialog> createState() => _OffsetDialogState();
}

class _OffsetDialogState extends State<_OffsetDialog> {
  final _field = TextEditingController(text: '0');
  String? _error;
  @override
  void dispose() {
    _field.dispose();
    super.dispose();
  }

  void _submit() {
    final value = double.tryParse(_field.text.trim());
    if (value == null || !value.isFinite) {
      setState(() => _error = '请输入有效的秒数');
    } else {
      Navigator.pop(context, value);
    }
  }

  @override
  Widget build(BuildContext context) => DialogFrame(
    title: '时间偏移',
    icon: lucide.clock,
    width: 360,
    body: TextField(
      controller: _field,
      autofocus: true,
      keyboardType: const TextInputType.numberWithOptions(decimal: true, signed: true),
      decoration: InputDecoration(labelText: '偏移秒数', helperText: '正数延后，负数提前', errorText: _error),
      onSubmitted: (_) => _submit(),
    ),
    actions: [
      FButton(
        mainAxisSize: .min,
        variant: .primary,
        size: .md,
        child: Text('应用'),
        onPress: _submit,
      ),
    ],
  );
}

class _CorrectionDialog extends StatefulWidget {
  const _CorrectionDialog({required this.count, required this.languages});
  final int count;
  final Json languages;

  @override
  State<_CorrectionDialog> createState() => _CorrectionDialogState();
}

class _CorrectionDialogState extends State<_CorrectionDialog> {
  String? _language;

  @override
  Widget build(BuildContext context) => DialogFrame(
    title: '纠正语言',
    width: 460,
    body: SingleChildScrollView(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('仅对勾选的 ${widget.count} 个文件生效，不改变默认识别语言。'),
          const SizedBox(height: 12),
          _SelectMenu<String>(
            label: '原声语言',
            value: _language,
            options: {
              for (final entry in widget.languages.entries)
                if (entry.key != 'auto') entry.key: entry.value.toString(),
            },
            onChanged: (value) => setState(() => _language = value),
          ),
          const SizedBox(height: 12),
          Text(
            '将跳过已有字幕，从头转写。可能被覆盖的同语言字幕和旧断点会先备份到媒体所在目录。其他语言的字幕保留在原处。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ],
      ),
    ),
    actions: [
      FButton(
        mainAxisSize: .min,
        variant: .ghost,
        size: .md,
        onPress: () => Navigator.pop(context),
        child: Text('取消'),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .primary,
        size: .md,
        onPress: _language == null ? null : () => Navigator.pop(context, _language),
        child: Text('从头转写'),
      ),
    ],
  );
}

class SettingsDialog extends StatefulWidget {
  const SettingsDialog({super.key, required this.state});
  final DesktopState state;
  @override
  State<SettingsDialog> createState() => _SettingsDialogState();
}

class _SettingsDialogState extends State<SettingsDialog> {
  DesktopState get state => widget.state;
  late final Json _values = {...state.settings};
  late final Map<String, String> _glossaries = object(_values['name_glossaries']).map(
    (language, value) => MapEntry(
      language,
      object(value).entries.map((entry) => '${entry.key}=${entry.value}').join('\n'),
    ),
  );
  late final _glossary = TextEditingController(text: _glossaries[_values['target_lang']] ?? '');
  late final _fields = <String, TextEditingController>{
    for (final key in [
      'model_dir',
      'default_video_dir',
      'translation_batch_size',
      'backup_max_files',
    ])
      key: TextEditingController(text: _values[key]?.toString() ?? ''),
  };
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _glossary.dispose();
    for (final controller in _fields.values) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _showAppearance(BuildContext source) async {
    try {
      await showMotionDialog(
        context,
        _AppearanceDialog(state: state),
        liveTheme: true,
        source: source,
      );
    } finally {
      state.previewAppearance(null);
    }
  }

  Future<void> _save(bool permanent) async {
    final batch = _values['send_all'] == true
        ? state.settings['translation_batch_size']
        : int.tryParse(_fields['translation_batch_size']!.text);
    final backup = int.tryParse(_fields['backup_max_files']!.text);
    if (batch is! int ||
        batch < 10 ||
        batch > 5000 ||
        backup == null ||
        backup < 0 ||
        backup > 10000) {
      setState(() => _error = '每批句数须为 10–5000，备份份数须为 0–10000。');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    _glossaries[_values['target_lang'] as String] = _glossary.text;
    try {
      state.settings = object(
        await state.call('save_settings', [
          {
            ..._values,
            'model_dir': _fields['model_dir']!.text,
            'default_video_dir': _fields['default_video_dir']!.text,
            'translation_batch_size': batch,
            'backup_max_files': backup,
            'glossary_texts': _glossaries,
          },
          permanent,
        ]),
      );
      if (mounted) Navigator.pop(context);
    } catch (error) {
      if (mounted)
        setState(() {
          _saving = false;
          _error = state._errorText(error);
        });
    }
  }

  Widget _folder(String key, String label) => Padding(
    padding: const EdgeInsets.only(bottom: 9),
    child: Row(
      children: [
        Expanded(
          child: TextField(
            controller: _fields[key],
            decoration: InputDecoration(labelText: label),
          ),
        ),
        const SizedBox(width: 7),
        FButton(
          mainAxisSize: .min,
          variant: .secondary,
          size: .sm,
          child: Text('浏览'),
          onPress: () => unawaited(
            state.run(() async {
              final controller = _fields[key]!;
              final path = await getDirectoryPath(
                initialDirectory: controller.text.isEmpty ? null : controller.text,
              );
              if (mounted && path != null) controller.text = path;
            }),
          ),
        ),
      ],
    ),
  );

  Widget _check(String key, String label) => SizedBox(
    width: 198,
    child: CheckboxListTile(
      title: Text(label),
      dense: true,
      contentPadding: EdgeInsets.zero,
      controlAffinity: ListTileControlAffinity.leading,
      value: _values[key] == true,
      onChanged: (value) => setState(() => _values[key] = value == true),
    ),
  );

  Widget _language(String key, String label, {bool auto = false}) {
    final languages = <String, String>{
      if (auto) 'auto': '自动检测',
      for (final entry in object(state.initial['languages']).entries)
        entry.key: entry.value.toString(),
    };
    final current = _values[key]?.toString();
    if (current != null && !languages.containsKey(current)) languages[current] = current;
    return _SelectMenu<String>(
      value: current,
      label: label,
      options: languages,
      onChanged: (value) {
        setState(() {
          if (key == 'target_lang') {
            _glossaries[_values[key] as String] = _glossary.text;
            _glossary.text = _glossaries[value] ?? '';
          }
          _values[key] = value;
        });
      },
    );
  }

  @override
  Widget build(BuildContext context) => DialogFrame(
    title: '更多设置',
    icon: lucide.settings,
    body: SingleChildScrollView(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Builder(
            builder: (source) => FButton(
              mainAxisSize: .min,
              variant: .secondary,
              size: .sm,
              prefix: Icon(Icons.palette_outlined),
              child: Text('外观'),
              onPress: _saving ? null : () => unawaited(_showAppearance(source)),
            ),
          ),
          const Divider(height: 20),
          Text('语音识别', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 11),
          _folder('model_dir', '模型目录'),
          _folder('default_video_dir', '默认视频目录'),
          _language('language', '识别语言', auto: true),
          Wrap(
            children: [
              _check('extract_audio', '提取音频'),
              _check('vad_filter', 'VAD 过滤'),
              _check('reuse_auto_lang', '复用同批语言检测'),
            ],
          ),
          const Divider(height: 20),
          Text('本地翻译 · Hy-MT2', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 10),
          _language('target_lang', '目标语言'),
          const SizedBox(height: 9),
          TextField(
            controller: _glossary,
            minLines: 2,
            maxLines: 4,
            decoration: const InputDecoration(labelText: '人名译法', hintText: '每行一组，例如 原名=译名'),
          ),
          Wrap(
            children: [
              _check('translation_only', '只要译文'),
              _check('send_all', '一次性发送全部文本'),
              _check('pause_before_embed', '嵌入前暂停确认'),
            ],
          ),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _fields['translation_batch_size'],
                  enabled: _values['send_all'] != true,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(labelText: '每批句数'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: TextField(
                  controller: _fields['backup_max_files'],
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(labelText: '备份份数', helperText: '0 表示不清理'),
                ),
              ),
            ],
          ),
          if (_error case final error?)
            Text(
              error,
              style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                color: Theme.of(context).colorScheme.error,
              ),
            ),
        ],
      ),
    ),
    actions: [
      Builder(
        builder: (source) => FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          prefix: Icon(Icons.history),
          child: Text('处理历史'),
          onPress: () => unawaited(
            showMotionDialog(context, RecordsDialog(state: state, cache: false), source: source),
          ),
        ),
      ),
      Builder(
        builder: (source) => FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          prefix: Icon(Icons.storage_rounded),
          child: Text('翻译缓存'),
          onPress: () => unawaited(
            showMotionDialog(context, RecordsDialog(state: state, cache: true), source: source),
          ),
        ),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .secondary,
        size: .sm,
        child: Text('本次有效'),
        onPress: _saving ? null : () => unawaited(_save(false)),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .primary,
        size: .md,
        child: Text('永久保存'),
        onPress: _saving ? null : () => unawaited(_save(true)),
      ),
    ],
  );
}

class _AppearanceDialog extends StatefulWidget {
  const _AppearanceDialog({required this.state});
  final DesktopState state;

  @override
  State<_AppearanceDialog> createState() => _AppearanceDialogState();
}

class _AppearanceDialogState extends State<_AppearanceDialog> {
  static const _presets = {
    '森林绿': Color(0xff326450),
    '海蓝': Color(0xff2563eb),
    '紫罗兰': Color(0xff7c3aed),
    '玫红': Color(0xffbe185d),
    '橘色': Color(0xffc2410c),
    '青绿': Color(0xff0f766e),
  };

  late _Appearance _draft = widget.state.appearance;
  late final _hex = TextEditingController(
    text: _draft.accent == null ? '' : _formatHexColor(_draft.accent!),
  );
  bool _saving = false;
  String? _error;

  bool get _invalidHex => _hex.text.trim().isNotEmpty && _parseHexColor(_hex.text) == null;

  @override
  void dispose() {
    _hex.dispose();
    super.dispose();
  }

  void _preview(_Appearance value) {
    setState(() {
      _draft = value;
      _error = null;
    });
    widget.state.previewAppearance(value);
  }

  void _selectAccent(Color? color) {
    final text = color == null ? '' : _formatHexColor(color);
    _hex.value = TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: text.length),
    );
    _preview((mode: _draft.mode, accent: color));
  }

  void _changeHex(String value) {
    final color = _parseHexColor(value);
    if (color != null || value.trim().isEmpty) {
      _preview((mode: _draft.mode, accent: color));
    } else {
      setState(() => _error = null);
    }
  }

  Future<void> _save() async {
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.state.saveAppearance(_draft);
      if (mounted) Navigator.pop(context);
    } on Exception {
      if (mounted) {
        setState(() {
          _saving = false;
          _error = '无法保存外观设置，请重试。';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !_saving,
    child: DialogFrame(
      title: '外观',
      icon: lucide.sparkles,
      width: 440,
      dismiss: !_saving,
      body: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _SelectMenu<ThemeMode>(
              value: _draft.mode,
              label: '界面模式',
              options: const {
                ThemeMode.system: '跟随系统',
                ThemeMode.light: '浅色',
                ThemeMode.dark: '深色',
              },
              onChanged: (mode) {
                if (!_saving) _preview((mode: mode, accent: _draft.accent));
              },
            ),
            const SizedBox(height: 18),
            Text('主题色', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              children: [
                for (final preset in _presets.entries)
                  ChoiceChip(
                    label: Text(preset.key),
                    avatar: CircleAvatar(backgroundColor: preset.value, radius: 8),
                    selected: _draft.accent == preset.value,
                    onSelected: _saving ? null : (_) => _selectAccent(preset.value),
                  ),
              ],
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _hex,
              enabled: !_saving,
              onChanged: _changeHex,
              decoration: InputDecoration(
                labelText: 'HEX 色值',
                hintText: '#326450',
                helperText: '留空使用默认配色',
                errorText: _invalidHex ? '请输入 6 位十六进制色值（# 可省略）' : null,
              ),
            ),
            if (_error case final error?)
              Text(
                error,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                  color: Theme.of(context).colorScheme.error,
                ),
              ),
          ],
        ),
      ),
      actions: [
        FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          child: Text('恢复默认'),
          onPress: _saving ? null : () => _selectAccent(null),
        ),
        FButton(
          mainAxisSize: .min,
          variant: .outline,
          size: .sm,
          child: Text('取消'),
          onPress: _saving ? null : () => Navigator.pop(context),
        ),
        FButton(
          mainAxisSize: .min,
          variant: .primary,
          size: .md,
          child: Text('保存'),
          onPress: _saving || _invalidHex ? null : () => unawaited(_save()),
        ),
      ],
    ),
  );
}

class ModelsDialog extends StatefulWidget {
  const ModelsDialog({super.key, required this.state});
  final DesktopState state;
  @override
  State<ModelsDialog> createState() => _ModelsDialogState();
}

class _ModelsDialogState extends State<ModelsDialog> {
  DesktopState get state => widget.state;

  @override
  void initState() {
    super.initState();
    unawaited(_refresh());
  }

  Future<void> _refresh() => state.run(state.refreshModels);

  Widget _row(String label, String model) {
    final data = object(state.models[model]);
    final loaded = data['loaded'] == true, running = data['running'] == true;
    final detail = data.isEmpty
        ? '检查中'
        : model == 'whisper'
        ? data['name']?.toString() ?? '未加载'
        : loaded
        ? (data['owned'] == true ? '已就绪 · 本应用启动' : '已就绪 · 外部启动')
        : running
        ? '端口已监听，服务未就绪'
        : '未加载';
    final enabled = state.idle && data.isNotEmpty;
    return ListTile(
      title: Text(label),
      subtitle: Text(detail),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          FButton(
            mainAxisSize: .min,
            variant: .secondary,
            size: .sm,
            child: Text('加载'),
            onPress: enabled && !loaded && !running
                ? () => unawaited(
                    state.run(() async {
                      await state.call('operate_model', [model, 'load']);
                    }),
                  )
                : null,
          ),
          FButton(
            mainAxisSize: .min,
            variant: .ghost,
            size: .sm,
            child: Text('卸下'),
            onPress: enabled && (loaded || running)
                ? () => unawaited(
                    state.run(() async {
                      await state.call('operate_model', [model, 'unload']);
                    }),
                  )
                : null,
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: Listenable.merge([state, state.modelUpdates]),
    builder: (context, _) => DialogFrame(
      title: '本地模型管理',
      icon: lucide.cpu,
      width: 590,
      body: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          _row('Whisper', 'whisper'),
          _row('Hy-MT2', 'hy-mt2'),
          if (state.modelDetail.isNotEmpty) Text(state.modelDetail),
        ],
      ),
      actions: [
        FButton(
          mainAxisSize: .min,
          variant: .secondary,
          size: .sm,
          child: Text('刷新状态'),
          onPress: state.ready && state.busy != 'model' ? () => unawaited(_refresh()) : null,
        ),
      ],
    ),
  );
}

class EditorDialog extends StatefulWidget {
  const EditorDialog({
    super.key,
    required this.state,
    required this.source,
    this.checkOnOpen = false,
  });
  final DesktopState state;
  final PreviewData source;
  final bool checkOnOpen;
  @override
  State<EditorDialog> createState() => _EditorDialogState();
}

List<String> _paginate(List<String> blocks, int size) => [
  for (var start = 0; start < blocks.length; start += size)
    blocks.sublist(start, math.min(blocks.length, start + size)).join('\n\n'),
];

Future<List<String>> _paginateLarge(List<String> blocks, int size) =>
    Isolate.run(() => _paginate(blocks, size));

class _EditorDialogState extends State<EditorDialog> {
  DesktopState get state => widget.state;
  final _editor = TextEditingController();
  final _find = TextEditingController();
  final _pageField = TextEditingController(text: '1');
  final _focus = FocusNode();
  final _editorScroll = ScrollController();
  final _pages = <String>[];
  final _cueCounts = <int, int>{};
  List<dynamic>? _issues;
  int _page = 0, _size = 100;
  int _pageDirection = 0;
  bool _working = false;
  String? _loadError;
  bool get _disabled => _working || _pages.isEmpty;

  @override
  void initState() {
    super.initState();
    _readSource();
  }

  void _readSource() =>
      unawaited(_analyze(widget.source.text, check: widget.checkOnOpen, rebuild: true));

  @override
  void dispose() {
    _editor.dispose();
    _find.dispose();
    _pageField.dispose();
    _focus.dispose();
    _editorScroll.dispose();
    super.dispose();
  }

  Future<void> _analyze(
    String text, {
    bool check = false,
    bool rebuild = false,
    double? shift,
    int? size,
  }) async {
    if (_working) return;
    setState(() {
      _working = true;
      _loadError = null;
    });
    try {
      final result = await state.analyze(
        text,
        fields: [if (rebuild) 'blocks', if (check) 'issues'],
        fallback: check ? widget.source.fallback : const [],
        paired: widget.source.paired,
        offset: shift,
      );
      if (!mounted) return;
      final pageSize = size ?? _size;
      final blocks = array(result['blocks']).cast<String>();
      final pages = !rebuild
          ? const <String>[]
          : text.length >= 64 * 1024
          ? await _paginateLarge(blocks, pageSize)
          : _paginate(blocks, pageSize);
      if (!mounted) return;
      setState(() {
        if (rebuild) {
          final index = _page * _size;
          _size = pageSize;
          _pages
            ..clear()
            ..addAll(pages);
          _cueCounts.clear();
          if (blocks.isNotEmpty) {
            for (var page = 0; page < pages.length; page++) {
              _cueCounts[page] = math.min(pageSize, blocks.length - page * pageSize);
            }
            if (PreviewData._timing.matchAsPrefix(blocks.first) == null) {
              _cueCounts[0] = _cueCounts[0]! - 1;
            }
          }
          if (_pages.isEmpty) _pages.add(result['text'] as String? ?? text);
          _showPage(index ~/ _size);
        }
        _issues = check ? array(result['issues']) : null;
        _working = false;
      });
    } catch (error) {
      if (mounted) {
        final message = state._errorText(error);
        setState(() {
          _working = false;
          if (_pages.isEmpty) _loadError = message;
        });
        if (_pages.isNotEmpty) state.toast(message);
      }
    }
  }

  void _storePage() {
    if (_pages.isEmpty || _pages[_page] == _editor.text) return;
    _cueCounts.remove(_page);
    _pages[_page] = _editor.text;
  }

  String _all() {
    if (_pages.isEmpty) return widget.source.text;
    _storePage();
    return _pages.where((page) => page.trim().isNotEmpty).join('\n\n');
  }

  void _showPage(int page) {
    if (_pages.isEmpty) return;
    _page = page.clamp(0, _pages.length - 1);
    _pageField.text = '${_page + 1}';
    _editor.value = TextEditingValue(
      text: _pages[_page],
      selection: const TextSelection.collapsed(offset: 0),
    );
    if (_editorScroll.hasClients) _editorScroll.jumpTo(0);
  }

  void _go(int page) {
    if (_disabled) return;
    _storePage();
    final bounded = page.clamp(0, math.max(0, _pages.length - 1)).toInt();
    setState(() {
      _pageDirection = bounded.compareTo(_page);
      _showPage(bounded);
    });
  }

  void _select(int start, int end) {
    _editor.selection = TextSelection(baseOffset: start, extentOffset: end);
    _focus.requestFocus();
  }

  void _findNext() {
    if (_disabled || _find.text.isEmpty) return;
    final query = RegExp(RegExp.escape(_find.text), caseSensitive: false, unicode: true);
    _storePage();
    final first = _editor.selection.isValid ? _editor.selection.end : 0;
    for (var step = 0; step <= _pages.length; step++) {
      final page = (_page + step) % _pages.length;
      if (step == _pages.length && first == 0) break;
      final match = query.allMatches(_pages[page], step == 0 ? first : 0).firstOrNull;
      if (match == null) continue;
      if (page != _page) _go(page);
      _select(match.start, match.end);
      return;
    }
    state.toast('未找到匹配字幕');
  }

  void _jumpIssue(dynamic raw) {
    if (_disabled) return;
    // Edits can add or remove cues without repaginating. A plain prefix counts
    // as a separate block in split_srt_blocks, but has no timeline to select.
    var row = array(raw).first as int;
    final first = _pages.firstWhere((page) => page.trim().isNotEmpty, orElse: () => '');
    if (PreviewData._timing.matchAsPrefix(first.trimLeft()) == null) row--;
    for (var page = 0; page < _pages.length && row >= 0; page++) {
      final count = _cueCounts.putIfAbsent(
        page,
        () => PreviewData._timing.allMatches(_pages[page]).length,
      );
      if (row < count) {
        _go(page);
        final match = PreviewData._timing.allMatches(_editor.text).elementAt(row);
        _select(match.start, match.end);
        return;
      }
      row -= count;
    }
  }

  Future<void> _apply(bool save) => state.run(() async {
    if (_disabled) return;
    final version = state.previewVersion;
    final text = _all();
    var path = widget.source.path;
    if (save) {
      setState(() => _working = true);
      try {
        path = await state.saveSubtitle(text, path);
      } finally {
        if (mounted) setState(() => _working = false);
      }
      if (!mounted || path == null || version != state.previewVersion) return;
    }
    state.applyPreview(
      PreviewData(
        text: text,
        path: path,
        file: widget.source.file,
        paired: widget.source.paired,
        fallback: widget.source.fallback,
      ),
    );
    if (mounted) Navigator.pop(context);
  });

  @override
  Widget build(BuildContext context) => DialogFrame(
    title: _working && _pages.isNotEmpty ? '字幕编辑 · 处理中…' : '字幕编辑',
    icon: lucide.file_pen_line,
    width: 900,
    body: SizedBox(
      height: 520,
      child: _loadError != null
          ? Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(_loadError!, maxLines: 4, overflow: TextOverflow.ellipsis),
                  const SizedBox(height: 12),
                  FButton(
                    mainAxisSize: .min,
                    variant: .secondary,
                    size: .sm,
                    prefix: Icon(Icons.refresh),
                    child: Text('重新读取'),
                    onPress: _readSource,
                  ),
                ],
              ),
            )
          : _pages.isEmpty
          ? Center(
              child: _Motion.enabled(context)
                  ? const CircularProgressIndicator(semanticsLabel: '正在读取…')
                  : const Text('正在读取…'),
            )
          : Column(
              children: [
                Wrap(
                  spacing: 7,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    FButton(
                      mainAxisSize: .min,
                      variant: .outline,
                      size: .sm,
                      prefix: Icon(Icons.chevron_left),
                      child: Text('上一页'),
                      onPress: !_working && _page > 0 ? () => _go(_page - 1) : null,
                    ),
                    FButton(
                      mainAxisSize: .min,
                      variant: .outline,
                      size: .sm,
                      prefix: Icon(Icons.chevron_right),
                      child: Text('下一页'),
                      onPress: !_working && _page + 1 < _pages.length ? () => _go(_page + 1) : null,
                    ),
                    SizedBox(
                      width: 56,
                      child: TextField(
                        controller: _pageField,
                        enabled: !_working,
                        keyboardType: TextInputType.number,
                        onSubmitted: (value) => _go((int.tryParse(value) ?? _page + 1) - 1),
                      ),
                    ),
                    Text('/ ${math.max(1, _pages.length)} 页'),
                    _SelectMenu<int>(
                      value: _size,
                      width: 56 + MediaQuery.textScalerOf(context).scale(14) * 5,
                      options: const {50: '50 段/页', 100: '100 段/页', 200: '200 段/页'},
                      onChanged: (value) {
                        if (!_working && value != _size) {
                          unawaited(_analyze(_all(), rebuild: true, size: value));
                        }
                      },
                    ),
                    SizedBox(
                      width: 142,
                      child: TextField(
                        controller: _find,
                        decoration: const InputDecoration(hintText: '搜索全文'),
                        onSubmitted: (_) => _findNext(),
                      ),
                    ),
                    FButton(
                      mainAxisSize: .min,
                      variant: .ghost,
                      size: .sm,
                      child: Text('查找下一个'),
                      onPress: _working ? null : _findNext,
                    ),
                  ],
                ),
                const SizedBox(height: 9),
                Expanded(
                  child: _MotionReveal(
                    onMount: true,
                    trigger: _page,
                    offset: Offset(_pageDirection * 8, 0),
                    child: TextField(
                      controller: _editor,
                      readOnly: _working,
                      onChanged: (_) {
                        if (_issues != null) setState(() => _issues = null);
                      },
                      focusNode: _focus,
                      scrollController: _editorScroll,
                      expands: true,
                      minLines: null,
                      maxLines: null,
                      textAlignVertical: TextAlignVertical.top,
                      style: const TextStyle(
                        fontFamily: 'Consolas',
                        fontFamilyFallback: ['Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI'],
                      ),
                      decoration: InputDecoration(
                        labelText: '当前页字幕',
                        alignLabelWithHint: true,
                        filled: true,
                        fillColor: Theme.of(context).colorScheme.surface,
                      ),
                    ),
                  ),
                ),
                if (_issues case final issues?) ...[
                  const SizedBox(height: 8),
                  Text(issues.isEmpty ? '未发现字幕质量问题' : '发现 ${issues.length} 处问题'),
                  if (issues.isNotEmpty)
                    Flexible(
                      child: ListView.builder(
                        itemCount: issues.length,
                        itemBuilder: (_, index) {
                          final issue = array(issues[index]);
                          return ListTile(
                            dense: true,
                            title: Text('第 ${(issue[0] as int) + 1} 段 · ${issue[2]}'),
                            subtitle: Text(array(issue[3]).join('、')),
                            onTap: () => _jumpIssue(issue),
                          );
                        },
                      ),
                    ),
                ],
              ],
            ),
    ),
    actions: [
      Builder(
        builder: (source) => FButton(
          mainAxisSize: .min,
          variant: .ghost,
          size: .sm,
          prefix: Icon(Icons.schedule_rounded),
          child: Text('时间偏移'),
          onPress: _disabled
              ? null
              : () async {
                  final offset = await readOffset(context, source: source);
                  if (offset != null && mounted) {
                    await _analyze(_all(), rebuild: true, shift: offset);
                  }
                },
        ),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .ghost,
        size: .sm,
        child: Text('检查全文'),
        onPress: _disabled ? null : () => unawaited(_analyze(_all(), check: true)),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .secondary,
        size: .sm,
        child: Text('应用到预览'),
        onPress: _disabled ? null : () => unawaited(_apply(false)),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .primary,
        size: .md,
        prefix: Icon(Icons.save_outlined),
        child: Text('保存字幕'),
        onPress: _disabled ? null : () => unawaited(_apply(true)),
      ),
    ],
  );
}

class PauseDialog extends StatefulWidget {
  const PauseDialog({super.key, required this.state, required this.request});
  final DesktopState state;
  final Json request;
  @override
  State<PauseDialog> createState() => _PauseDialogState();
}

class _PauseDialogState extends State<PauseDialog> {
  late final TextEditingController _editor;
  bool _sending = false;
  DesktopState get state => widget.state;

  @override
  void initState() {
    super.initState();
    _editor = TextEditingController(text: widget.request['text'] as String? ?? '');
    state.addListener(_watch);
  }

  void _watch() {
    if (state.pause?['token'] != widget.request['token']) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        final route = ModalRoute.of(context);
        if (route != null && route.isActive) {
          Navigator.of(context).removeRoute(route);
        }
      });
    }
  }

  @override
  void dispose() {
    state.removeListener(_watch);
    _editor.dispose();
    super.dispose();
  }

  Future<void> _send(String action) async {
    if (_sending) return;
    setState(() => _sending = true);
    await state.run(() async {
      if (action == 'stop') {
        if (await ask(context, '停止当前任务？', '已写入的检查点会保留。')) await state.call('stop');
      } else {
        await state.call('finish_pause', [
          widget.request['token'],
          action,
          _editor.text == widget.request['text'] ? null : _editor.text,
        ]);
      }
    });
    if (mounted) setState(() => _sending = false);
  }

  @override
  Widget build(BuildContext context) => PopScope<void>(
    canPop: false,
    onPopInvokedWithResult: (didPop, _) {
      if (!didPop) unawaited(_send('skip'));
    },
    child: DialogFrame(
      title: "确认嵌入字幕 · ${widget.request['file_name']}",
      icon: lucide.file_text,
      width: 850,
      dismiss: false,
      body: SizedBox(
        height: 430,
        child: TextField(
          controller: _editor,
          expands: true,
          minLines: null,
          maxLines: null,
          textAlignVertical: TextAlignVertical.top,
          decoration: const InputDecoration(labelText: '嵌入前预览和编辑字幕'),
        ),
      ),
      actions: [
        FButton(
          mainAxisSize: .min,
          variant: .destructive,
          size: .sm,
          child: Text('停止任务'),
          onPress: _sending ? null : () => unawaited(_send('stop')),
        ),
        FButton(
          mainAxisSize: .min,
          variant: .secondary,
          size: .sm,
          child: Text('跳过，保留外挂 SRT'),
          onPress: _sending ? null : () => unawaited(_send('skip')),
        ),
        FButton(
          mainAxisSize: .min,
          variant: .primary,
          size: .md,
          child: Text('确认嵌入'),
          onPress: _sending ? null : () => unawaited(_send('embed')),
        ),
      ],
    ),
  );
}

class MediaDialog extends StatefulWidget {
  const MediaDialog({super.key, required this.state, required this.embed});
  final DesktopState state;
  final bool embed;
  @override
  State<MediaDialog> createState() => _MediaDialogState();
}

class _MediaDialogState extends State<MediaDialog> {
  DesktopState get state => widget.state;
  final _entries = <dynamic>[];
  String? _video, _subtitle;
  bool _convert = false, _starting = false;

  Future<void> _pick(bool video) => state.run(() async {
    if (video) {
      final files = await pickMedia(state, video: true, multi: !widget.embed);
      if (!mounted || files.isEmpty) return;
      if (!widget.embed) {
        setState(() {
          final known = _entries.toSet();
          for (final path in files) {
            if (known.add(path)) _entries.add(path);
          }
        });
        return;
      }
      final file = files.first;
      setState(() {
        _video = file;
        _subtitle = null;
      });
      final match = await state.call('match', [file]) as String?;
      if (mounted && _video == file && _subtitle == null) setState(() => _subtitle = match);
    } else {
      final file = await openFile(acceptedTypeGroups: [srtType]);
      if (!mounted || file == null) return;
      setState(() => _subtitle = file.path);
      if (_video == null) {
        final match = await state.call('match', [file.path]) as String?;
        if (mounted && _subtitle == file.path && _video == null) setState(() => _video = match);
      }
    }
  });

  Future<void> _start() async {
    final kind = widget.embed ? '嵌入' : '提取';
    if (!await ask(
      context,
      '确认$kind ${_entries.length} 个文件的字幕？',
      widget.embed
          ? '嵌入成功且通过时长验证后，原视频与字幕文件会被删除。'
          : _convert
          ? '转换为 MP4 成功且通过时长验证后，原视频会被删除。'
          : '字幕将输出到视频所在目录。',
    ))
      return;
    if (!mounted) return;
    setState(() => _starting = true);
    await state.run(() async {
      await state.call('start_media', [
        widget.embed ? 'embed' : 'extract',
        List.of(_entries),
        _convert,
      ]);
      if (mounted) Navigator.pop(context);
    });
    if (mounted) setState(() => _starting = false);
  }

  @override
  Widget build(BuildContext context) => DialogFrame(
    title: widget.embed ? '嵌入字幕' : '提取字幕',
    icon: widget.embed ? lucide.folder_input : lucide.folder_output,
    body: SizedBox(
      height: 345,
      child: Column(
        children: [
          if (widget.embed) ...[
            ListTile(
              dense: true,
              title: Text(_video ?? '请选择视频'),
              trailing: FButton(
                mainAxisSize: .min,
                variant: .secondary,
                size: .sm,
                child: Text('选择视频'),
                onPress: () => unawaited(_pick(true)),
              ),
            ),
            ListTile(
              dense: true,
              title: Text(_subtitle ?? '请选择字幕'),
              trailing: FButton(
                mainAxisSize: .min,
                variant: .secondary,
                size: .sm,
                child: Text('选择字幕'),
                onPress: () => unawaited(_pick(false)),
              ),
            ),
            FButton(
              mainAxisSize: .min,
              variant: .secondary,
              size: .sm,
              child: Text('添加到列表'),
              onPress: _video != null && _subtitle != null
                  ? () => setState(() {
                      if (!_entries.any((entry) => entry[0] == _video))
                        _entries.add([_video!, _subtitle!]);
                      _video = _subtitle = null;
                    })
                  : null,
            ),
          ] else
            Row(
              children: [
                FButton(
                  mainAxisSize: .min,
                  variant: .secondary,
                  size: .sm,
                  child: Text('选择视频'),
                  onPress: () => unawaited(_pick(true)),
                ),
                Checkbox(value: _convert, onChanged: (value) => setState(() => _convert = value!)),
                const Text('提取后转为 MP4'),
              ],
            ),
          const Divider(),
          Expanded(
            child: ListView.builder(
              itemCount: _entries.length,
              itemBuilder: (_, index) {
                final entry = _entries[index];
                return ListTile(
                  dense: true,
                  title: Text(basename(widget.embed ? entry[0] as String : entry as String)),
                  subtitle: widget.embed ? Text(basename(entry[1] as String)) : null,
                  trailing: IconButton(
                    tooltip: '移除',
                    icon: const Icon(Icons.close),
                    onPressed: () => setState(() => _entries.removeAt(index)),
                  ),
                );
              },
            ),
          ),
        ],
      ),
    ),
    actions: [
      FButton(
        mainAxisSize: .min,
        variant: .ghost,
        size: .sm,
        prefix: Icon(Icons.delete_outline_rounded),
        child: Text('清空'),
        onPress: _entries.isEmpty ? null : () => setState(_entries.clear),
      ),
      FButton(
        mainAxisSize: .min,
        variant: .primary,
        size: .md,
        child: Text('开始'),
        onPress: _entries.isEmpty || _starting ? null : () => unawaited(_start()),
      ),
    ],
  );
}

class RecordsDialog extends StatefulWidget {
  const RecordsDialog({super.key, required this.state, required this.cache});
  final DesktopState state;
  final bool cache;
  @override
  State<RecordsDialog> createState() => _RecordsDialogState();
}

class _RecordsDialogState extends State<RecordsDialog> {
  DesktopState get state => widget.state;
  final _selected = <String>{};
  dynamic _data;
  String _group = 'done';
  int _page = 0, _direction = 1;
  bool _working = false;
  String? _error;
  List<dynamic> get entries => widget.cache ? array(_data) : array(object(_data)[_group]);

  @override
  void initState() {
    super.initState();
    unawaited(_load(widget.cache ? 'cache' : 'history'));
  }

  Future<void> _load(String command, [List<dynamic> args = const []]) async {
    setState(() {
      _working = true;
      _error = null;
    });
    try {
      final data = await state.call(command, args);
      if (!mounted) return;
      setState(() {
        _data = data;
        if (_page * 50 >= entries.length) _direction = -1;
        _page = _page.clamp(0, math.max(0, (entries.length - 1) ~/ 50));
        _selected.clear();
      });
    } catch (error) {
      if (mounted) setState(() => _error = state._errorText(error));
    } finally {
      if (mounted) setState(() => _working = false);
    }
  }

  Future<void> _remove({bool clear = false}) async {
    if (!await ask(
      context,
      clear ? '清空翻译缓存？' : '${_group == 'ignored' ? '恢复' : '删除'}选中的 ${_selected.length} 条记录？',
      widget.cache ? '下次处理时会重新翻译。' : '此操作仅更新记录。',
    ))
      return;
    if (!mounted) return;
    if (widget.cache) {
      await _load('cache', [clear ? null : _selected.toList(), clear]);
    } else {
      await _load('remove_history', [_group, _selected.toList()]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final all = entries;
    final pages = math.max(1, (all.length / 50).ceil());
    final cache = widget.cache;
    final working = _working;
    // Capture labels and selection for lazy builders on the outgoing page.
    final visible = all
        .skip(_page * 50)
        .take(50)
        .map((item) {
          final key = (cache ? array(item).first : item).toString();
          final label = cache ? array(item).last.toString() : basename(key);
          return (key, label, _selected.contains(key));
        })
        .toList(growable: false);
    final message = _error ?? (working ? '正在读取…' : '暂无记录');
    return ListenableBuilder(
      listenable: state,
      builder: (context, _) => DialogFrame(
        title: "${widget.cache ? '翻译缓存' : '处理历史'} · ${all.length} 条",
        icon: lucide.history,
        body: SizedBox(
          height: 390,
          child: Column(
            children: [
              if (!widget.cache)
                Stack(
                  children: [
                    Positioned.fill(
                      child: AnimatedAlign(
                        duration: _Motion.duration(context, _Motion.content),
                        curve: _Motion.settle,
                        alignment: _group == 'done' ? Alignment.centerLeft : Alignment.centerRight,
                        child: FractionallySizedBox(
                          widthFactor: .5,
                          heightFactor: 1,
                          child: Padding(
                            padding: const EdgeInsets.all(1),
                            child: DecoratedBox(
                              decoration: BoxDecoration(
                                color: Theme.of(context).colorScheme.primary.withValues(alpha: .12),
                                borderRadius: BorderRadius.circular(100),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                    SegmentedButton<String>(
                      expandedInsets: EdgeInsets.zero,
                      style: const ButtonStyle(
                        backgroundColor: WidgetStatePropertyAll(Colors.transparent),
                      ),
                      segments: const [
                        ButtonSegment(value: 'done', label: Text('已完成')),
                        ButtonSegment(value: 'ignored', label: Text('已忽略')),
                      ],
                      selected: {_group},
                      onSelectionChanged: _working
                          ? null
                          : (value) => setState(() {
                              _group = value.first;
                              _direction = _group == 'ignored' ? 1 : -1;
                              _page = 0;
                              _selected.clear();
                            }),
                    ),
                  ],
                ),
              SizedBox(
                height: 4,
                child: _working
                    ? LinearProgressIndicator(
                        value: _Motion.enabled(context) ? null : 1,
                        semanticsLabel: '正在读取…',
                        semanticsValue: '进度未知',
                        borderRadius: BorderRadius.circular(4),
                      )
                    : null,
              ),
              Expanded(
                child: ClipRect(
                  child: _PageMotion(
                    direction: _direction,
                    placeholder: visible.isEmpty,
                    child: visible.isEmpty
                        ? Center(key: ValueKey(message), child: Text(message))
                        : ListView.builder(
                            key: ValueKey((_group, _page)),
                            itemCount: visible.length,
                            itemBuilder: (_, index) {
                              final (key, label, selected) = visible[index];
                              return CheckboxListTile(
                                dense: true,
                                controlAffinity: ListTileControlAffinity.leading,
                                value: selected,
                                title: Tooltip(message: key, child: Text(label)),
                                onChanged: working
                                    ? null
                                    : (checked) => setState(() {
                                        if (checked!) {
                                          _selected.add(key);
                                        } else {
                                          _selected.remove(key);
                                        }
                                      }),
                              );
                            },
                          ),
                  ),
                ),
              ),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  FButton(
                    mainAxisSize: .min,
                    variant: .outline,
                    size: .sm,
                    prefix: Icon(Icons.chevron_left),
                    child: Text('上一页'),
                    onPress: !working && _page > 0
                        ? () => setState(() {
                            _page--;
                            _direction = -1;
                          })
                        : null,
                  ),
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 9),
                    child: Text('第 ${_page + 1} / $pages 页'),
                  ),
                  FButton(
                    mainAxisSize: .min,
                    variant: .outline,
                    size: .sm,
                    prefix: Icon(Icons.chevron_right),
                    child: Text('下一页'),
                    onPress: !working && _page + 1 < pages
                        ? () => setState(() {
                            _page++;
                            _direction = 1;
                          })
                        : null,
                  ),
                ],
              ),
            ],
          ),
        ),
        actions: [
          if (widget.cache)
            FButton(
              mainAxisSize: .min,
              variant: .destructive,
              size: .sm,
              child: Text('清空缓存'),
              onPress: state.idle && !_working && all.isNotEmpty
                  ? () => unawaited(_remove(clear: true))
                  : null,
            ),
          FButton(
            mainAxisSize: .min,
            variant: .secondary,
            size: .sm,
            child: Text(_group == 'ignored' ? '恢复选中' : '删除选中'),
            onPress: state.idle && !_working && _selected.isNotEmpty
                ? () => unawaited(_remove())
                : null,
          ),
        ],
      ),
    );
  }
}

class ResultsDialog extends StatelessWidget {
  const ResultsDialog(this.summary, {super.key});
  final Json summary;

  @override
  Widget build(BuildContext context) {
    final rows = array(summary['rows']).map(object).toList();
    final theme = Theme.of(context);
    final kind = const {'pipeline': '主队列', 'embed': '嵌入字幕', 'extract': '提取字幕'}[summary['kind']];
    final counts = [
      for (final status in ['成功', '失败', '跳过', '已停止'])
        '$status ${rows.where((row) => row['status'] == status).length}',
    ];
    return DialogFrame(
      title: '最近一轮处理结果',
      icon: lucide.clipboard_check,
      width: 760,
      body: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('$kind  ·  ${summary['started']}  ·  共 ${rows.length} 个文件'),
          const SizedBox(height: 8),
          Text(counts.join('     '), style: theme.textTheme.titleMedium),
          const SizedBox(height: 12),
          Flexible(
            child: ListView.separated(
              shrinkWrap: true,
              itemCount: rows.length,
              separatorBuilder: (_, _) => const Divider(height: 16),
              itemBuilder: (context, index) {
                final row = rows[index];
                final path = row['path'].toString();
                final status = row['status'];
                final reason = row['reason']?.toString() ?? '';
                final color = status == '失败' ? theme.colorScheme.error : theme.colorScheme.primary;
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Text('$status', style: theme.textTheme.labelLarge?.copyWith(color: color)),
                        const SizedBox(width: 12),
                        Expanded(child: Text(p.basename(path), overflow: TextOverflow.ellipsis)),
                        const SizedBox(width: 10),
                        Text('${row['elapsed']}', style: theme.textTheme.bodySmall),
                      ],
                    ),
                    const SizedBox(height: 4),
                    SelectableText('来源  $path', style: theme.textTheme.bodySmall),
                    for (final output in array(row['outputs']))
                      SelectableText('输出  $output', style: theme.textTheme.bodySmall),
                    if (reason.isNotEmpty)
                      SelectableText(
                        reason,
                        style: theme.textTheme.bodySmall?.copyWith(color: color),
                      ),
                  ],
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
