part of 'main.dart';

/// Backend snapshots own the order and active flags. Selection stays local.
class _JobQueue extends ChangeNotifier {
  _JobQueue(this.onSelectionChanged);
  final VoidCallback onSelectionChanged;
  final _runnable = <String>{};
  List<String> get unchecked => paths.where((path) => !selected.contains(path)).toList();

  final hasJobs = ValueNotifier(false);
  final selectionUpdates = _PanelUpdates();
  List<Json> jobs = const [];
  Set<String> paths = {};
  final selected = <String>{};
  final _inactive = <String>{};
  int _selectedInactive = 0;

  bool get hasInactive => _inactive.isNotEmpty;
  bool get canChangeSelection => _selectedInactive > 0;

  void replace(dynamic items) {
    // Keep the previous snapshot intact for any rows that are still animating out.
    final previousPaths = paths;
    jobs = <Json>[];
    paths = {};
    _inactive.clear();
    _selectedInactive = 0;
    _runnable.clear();
    for (final item in array(items)) {
      final job = item is Json ? item : object(item);
      final path = job['path'] as String;
      jobs.add(job);
      paths.add(path);
      if (!previousPaths.contains(path) && job['ignored'] != true) selected.add(path);
      if (job['ignored'] != true) _runnable.add(path);
      if (job['active'] != true) {
        _inactive.add(path);
        if (selected.contains(path)) _selectedInactive++;
      }
    }
    selected.retainAll(paths);
    hasJobs.value = selected.any(_runnable.contains);
    notifyListeners();
  }

  void _selectionChanged() {
    hasJobs.value = selected.any(_runnable.contains);
    selectionUpdates.refresh();
    onSelectionChanged();
  }

  void setSelected(String path, bool value) {
    if (!paths.contains(path)) return;
    final changed = value ? selected.add(path) : selected.remove(path);
    if (!changed) return;
    if (_inactive.contains(path)) _selectedInactive += value ? 1 : -1;
    _selectionChanged();
  }

  void selectOnly(String path) {
    if (!paths.contains(path) || (selected.length == 1 && selected.contains(path))) return;
    selected
      ..clear()
      ..add(path);
    _selectedInactive = _inactive.contains(path) ? 1 : 0;
    _selectionChanged();
  }

  void toggleAll() {
    if (selected.length == jobs.length) {
      selected.clear();
      _selectedInactive = 0;
    } else {
      selected.addAll(paths);
      _selectedInactive = _inactive.length;
    }
    _selectionChanged();
  }
}

/// The backend owns the order. Departing rows only exist in this view.
class _QueueList extends StatefulWidget {
  const _QueueList({required this.state});
  final DesktopState state;

  @override
  State<_QueueList> createState() => _QueueListState();
}

class _QueueListState extends State<_QueueList> with TickerProviderStateMixin {
  // Collapsing an unbounded number of lazy rows would build the entire queue at once.
  static const _maxExits = 16;
  final _exits = <String, Animation<double>>{};
  final _controllers = <AnimationController>{};
  Set<String> _paths = const {};
  Set<String>? _enterFrom;
  List<Json> _rows = const [];
  _JobQueue get queue => widget.state.queue;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncRows();
  }

  @override
  void didUpdateWidget(_QueueList oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncRows();
  }

  void _clearExits() {
    for (final controller in _controllers) {
      controller.dispose();
    }
    _controllers.clear();
    _exits.clear();
  }

  @override
  void dispose() {
    _clearExits();
    super.dispose();
  }

  void _syncRows() {
    final previous = _paths;
    _paths = queue.paths;
    if (!_Motion.enabled(context)) {
      _clearExits();
      _enterFrom = null;
      _rows = queue.jobs;
      return;
    }
    if (identical(previous, _paths)) return;
    _enterFrom = widget.state.ready ? previous : null;
    // Lazy rows first reached by scrolling later must not replay the entrance.
    WidgetsBinding.instance.addPostFrameCallback((_) => _enterFrom = null);
    _exits.removeWhere((path, _) => _paths.contains(path));
    final removed = previous.where((path) => !_paths.contains(path)).take(_maxExits + 1).toList();
    if (removed.length + _exits.length > _maxExits) {
      _clearExits();
    } else if (removed.isNotEmpty) {
      _animateExit(removed);
    }
    if (_exits.isEmpty) {
      _rows = queue.jobs;
      return;
    }
    final remaining = queue.jobs.iterator;
    final rows = <Json>[];
    for (final old in _rows) {
      if (_exits.containsKey(old['path'])) {
        rows.add(old);
      } else if (remaining.moveNext()) {
        rows.add(remaining.current);
      }
    }
    while (remaining.moveNext()) {
      rows.add(remaining.current);
    }
    _rows = rows;
  }

  void _animateExit(List<String> paths) {
    final controller = AnimationController(vsync: this, duration: _Motion.content);
    _controllers.add(controller);
    final size = controller.drive(CurveTween(curve: _Motion.standard.flipped));
    for (final path in paths) {
      _exits[path] = size;
    }
    controller.reverse(from: 1).then((_) {
      if (!_controllers.remove(controller)) return;
      controller.dispose();
      // A path may have been added again or removed by a later snapshot.
      _exits.removeWhere((_, animation) => identical(animation, size));
      setState(() {
        _rows = _rows.where((row) {
          final path = row['path'];
          return _paths.contains(path) || _exits.containsKey(path);
        }).toList();
      });
    });
  }

  void _reorder(int from, int to) {
    final state = widget.state;
    if (!state.ready || from >= _rows.length || from == to) return;
    final path = _rows[from]['path'] as String;
    final order = queue.jobs.map((job) => job['path'] as String).toList();
    if (!order.remove(path)) return;
    final preceding = _rows
        .take(to + (to > from ? 1 : 0))
        .map((row) => row['path'] as String)
        .where((other) => other != path && queue.paths.contains(other))
        .length;
    order.insert(preceding, path);
    unawaited(state.run(() async {
      await state.call('change_queue', ['reorder', order]);
    }));
  }

  Widget _proxy(Widget child, int index, Animation<double> animation) {
    final colors = Theme.of(context).colorScheme;
    final lift = _Motion.enabled(context)
        ? animation.drive(CurveTween(curve: _Motion.settle))
        : kAlwaysCompleteAnimation;
    return AnimatedBuilder(
      animation: lift,
      child: child,
      builder: (_, child) => Material(
        elevation: 4 * lift.value,
        color: colors.surfaceContainerHigh,
        shadowColor: colors.shadow.withValues(alpha: .25),
        borderRadius: BorderRadius.circular(12),
        clipBehavior: Clip.antiAlias,
        child: child,
      ),
    );
  }

  Widget _buildRow(BuildContext context, int index) {
    final job = _rows[index];
    final path = job['path'] as String;
    final exit = _exits[path];
    // Keep selection ink inside the scrolling, shrinking row, off the card's header and footer.
    final tile = Material(
      type: MaterialType.transparency,
      child: _QueueTile(state: widget.state, job: job, index: index),
    );
    if (exit == null) {
      return _MotionReveal(
        key: ValueKey(path),
        onMount: _enterFrom?.contains(path) == false,
        offset: const Offset(0, 5),
        initialOpacity: .65,
        child: tile,
      );
    }
    return SizeTransition(
      key: ValueKey(path),
      sizeFactor: exit,
      alignment: Alignment.topCenter,
      child: FadeTransition(
        opacity: exit.drive(CurveTween(curve: const Interval(.35, 1))),
        child: ExcludeSemantics(child: ExcludeFocus(child: IgnorePointer(child: tile))),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      if (_rows.isNotEmpty)
        ReorderableListView.builder(
          scrollController: widget.state.queueScroll,
          buildDefaultDragHandles: false,
          itemCount: _rows.length,
          proxyDecorator: _proxy,
          onReorderItem: _reorder,
          itemBuilder: _buildRow,
        ),
      IgnorePointer(
        child: AnimatedSwitcher(
          key: ValueKey(_Motion.enabled(context)),
          duration: _Motion.duration(context, _Motion.content),
          reverseDuration: _Motion.duration(context, _Motion.feedback),
          switchInCurve: const Interval(.35, 1, curve: _Motion.settle),
          switchOutCurve: Curves.easeInCubic,
          child: _paths.isEmpty
              ? const _Empty(
                  icon: Icons.upload_file_rounded,
                  title: '拖入视频、音频或文件夹',
                  detail: '拖动列表右侧手柄可调整顺序',
                )
              : const SizedBox.shrink(),
        ),
      ),
    ],
  );
}

class _QueueTile extends StatefulWidget {
  const _QueueTile({required this.state, required this.job, required this.index});

  final DesktopState state;
  final Json job;
  final int index;

  @override
  State<_QueueTile> createState() => _QueueTileState();
}

class _QueueTileState extends State<_QueueTile> {
  _JobQueue get queue => widget.state.queue;
  String get path => widget.job['path'] as String;
  late bool _selected;

  @override
  void initState() {
    super.initState();
    _selected = queue.selected.contains(path);
    queue.selectionUpdates.addListener(_syncSelection);
  }

  @override
  void didUpdateWidget(_QueueTile oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.state != widget.state) {
      oldWidget.state.queue.selectionUpdates.removeListener(_syncSelection);
      queue.selectionUpdates.addListener(_syncSelection);
    }
    _selected = queue.selected.contains(path);
  }

  void _syncSelection() {
    final selected = queue.selected.contains(path);
    if (selected != _selected) setState(() => _selected = selected);
  }

  @override
  void dispose() {
    queue.selectionUpdates.removeListener(_syncSelection);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final job = widget.job;
    final state = widget.state;
    final ignored = job['ignored'] == true;
    final active = job['active'] == true;
    final audio = job['audio'] == true;
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final size = (job['size'] as String? ?? '').replaceAll('[', '').replaceAll(']', '');
    final details = [audio ? '音频' : '视频', if (size.isNotEmpty) size].join(' · ');
    final status = ignored
        ? '已忽略'
        : state.hold == 'paused'
        ? '已暂停'
        : '处理中';
    return ListTile(
      dense: true,
      selected: _selected,
      shape: Border(bottom: BorderSide(color: colors.outlineVariant.withValues(alpha: .35))),
      selectedColor: colors.onSurface,
      selectedTileColor: colors.primary.withValues(alpha: active ? .11 : .045),
      textColor: ignored ? colors.onSurfaceVariant : colors.onSurface,
      leading: Checkbox(
        value: _selected,
        semanticLabel: job['name'].toString(),
        onChanged: state.ready ? (value) => queue.setSelected(path, value!) : null,
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 7),
      title: Tooltip(
        message: path,
        child: Text(
          job['name'].toString(),
          overflow: TextOverflow.ellipsis,
          maxLines: 1,
          style: theme.textTheme.bodyMedium?.copyWith(
            decoration: ignored ? TextDecoration.lineThrough : null,
            color: ignored ? colors.onSurfaceVariant : colors.onSurface,
          ),
        ),
      ),
      subtitle: Row(
        children: [
          Icon(
            audio ? Icons.audiotrack_rounded : Icons.movie_outlined,
            size: 14,
            color: colors.onSurfaceVariant,
          ),
          const SizedBox(width: 5),
          Flexible(
            child: Text(
              details,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(color: colors.onSurfaceVariant),
            ),
          ),
          if (ignored || active) ...[
            const SizedBox(width: 12),
            Text(
              status,
              style: theme.textTheme.labelMedium?.copyWith(
                color: ignored ? colors.onSurfaceVariant : colors.primary,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ],
      ),
      trailing: ReorderableDragStartListener(
        index: widget.index,
        enabled: state.ready && queue.paths.contains(path),
        child: Padding(
          padding: const EdgeInsets.all(7),
          child: Icon(Icons.drag_handle, size: 18, color: colors.onSurfaceVariant),
        ),
      ),
      onTap: !state.ready
          ? null
          : () {
              queue.selectOnly(path);
              if (state.idle) {
                unawaited(state.run(() => state.openPreview(path, media: true)));
              }
            },
    );
  }
}
