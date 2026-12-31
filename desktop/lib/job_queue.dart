part of 'main.dart';

/// Backend snapshots own the order and active flags. Selection stays local.
class _JobQueue extends ChangeNotifier {
  _JobQueue(this.onSelectionChanged);
  final VoidCallback onSelectionChanged;
  final hasJobs = ValueNotifier(false);
  final selectionUpdates = _PanelUpdates();
  final activityUpdates = _PanelUpdates();
  String? _current;
  final _failed = <String>{};

  void updateActivity(String type, String path) {
    if (_byPath[path]?['active'] != true) return;
    if (type == 'file_started') {
      _current = path;
      _failed.remove(path);
    } else {
      if (_current == path) _current = null;
      if (type == 'file_failed') _failed.add(path);
    }
    activityUpdates.refresh();
  }

  String activity(String path, String hold) {
    if (_failed.contains(path)) return '处理失败';
    if (_current != path) return '等待处理';
    return switch (hold) {
      'paused' => '已暂停',
      'pending' => '正在暂停',
      _ => '处理中',
    };
  }

  // The insertion-ordered map owns live membership. Only materialize snapshots
  // when read, so a burst of completions can share one render pass.
  Map<String, Json> _byPath = {};
  List<Json>? _jobs;
  Set<String>? _paths;
  List<Json> get jobs => _jobs ??= _byPath.values.toList(growable: false);
  Set<String> get paths => _paths ??= _byPath.keys.toSet();
  List<String> get unchecked => _byPath.keys.where((path) => !selected.contains(path)).toList();
  final selected = <String>{};
  int _inactive = 0, _runnable = 0;
  int _selectedInactive = 0, _selectedRunnable = 0;

  bool get hasInactive => _inactive > 0;
  bool get canChangeSelection => _selectedInactive > 0;

  void _publish() {
    _jobs = null;
    _paths = null;
    hasJobs.value = _selectedRunnable > 0;
    notifyListeners();
  }

  void removeCompleted(String path) {
    final job = _byPath[path];
    if (job == null || job['active'] != true) return;
    _byPath.remove(path);
    if (_current == path) _current = null;
    _failed.remove(path);
    final wasSelected = selected.remove(path);
    if (job['ignored'] != true) {
      _runnable--;
      if (wasSelected) _selectedRunnable--;
    }
    _publish();
  }

  void _insert(List<dynamic> items, {Map<String, Json>? previous}) {
    for (final item in items) {
      final job = item is Json ? item : object(item);
      final path = job['path'] as String;
      if (_byPath.containsKey(path)) continue;
      _byPath[path] = job;
      if (job['ignored'] != true) {
        _runnable++;
        if (previous?.containsKey(path) != true) selected.add(path);
        if (selected.contains(path)) _selectedRunnable++;
      }
      if (job['active'] != true) {
        _inactive++;
        if (selected.contains(path)) _selectedInactive++;
      }
    }
  }

  void append(List<dynamic> items) {
    final before = _byPath.length;
    _insert(items);
    if (_byPath.length != before) _publish();
  }

  void replace(dynamic items) {
    final previous = _byPath;
    _byPath = {};
    _inactive = _runnable = _selectedInactive = _selectedRunnable = 0;
    _insert(array(items), previous: previous);
    selected.removeWhere((path) => !_byPath.containsKey(path));
    if (_byPath[_current]?['active'] != true) _current = null;
    _failed.removeWhere((path) => _byPath[path]?['active'] != true);
    _publish();
  }

  void _selectionChanged() {
    hasJobs.value = _selectedRunnable > 0;
    selectionUpdates.refresh();
    onSelectionChanged();
  }

  void setSelected(String path, bool value) {
    final job = _byPath[path];
    if (job == null) return;
    final changed = value ? selected.add(path) : selected.remove(path);
    if (!changed) return;
    if (job['active'] != true) _selectedInactive += value ? 1 : -1;
    if (job['ignored'] != true) _selectedRunnable += value ? 1 : -1;
    _selectionChanged();
  }

  void selectOnly(String path) {
    final job = _byPath[path];
    if (job == null || (selected.length == 1 && selected.contains(path))) return;
    selected
      ..clear()
      ..add(path);
    _selectedInactive = job['active'] == true ? 0 : 1;
    _selectedRunnable = job['ignored'] == true ? 0 : 1;
    _selectionChanged();
  }

  void toggleAll() {
    if (selected.length == _byPath.length) {
      selected.clear();
      _selectedInactive = _selectedRunnable = 0;
    } else {
      selected.addAll(_byPath.keys);
      _selectedInactive = _inactive;
      _selectedRunnable = _runnable;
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
    if (!DesktopMotion.enabled(context)) {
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
    final controller = AnimationController(vsync: this, duration: DesktopMotion.content);
    _controllers.add(controller);
    final size = controller.drive(CurveTween(curve: DesktopMotion.standard.flipped));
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
    unawaited(
      state.run(() async {
        await state.call('change_queue', ['reorder', order]);
      }),
    );
  }

  Widget _buildRow(int index, double extent) {
    final job = _rows[index];
    final path = job['path'] as String;
    final exit = _exits[path];
    // Keep selection ink inside the scrolling, shrinking row, off the card's header and footer.
    final tile = Material(
      type: MaterialType.transparency,
      child: _QueueTile(state: widget.state, job: job, index: index),
    );
    if (exit == null) {
      return MotionReveal(
        key: ValueKey(path),
        onMount: _enterFrom?.contains(path) == false,
        initialOpacity: .65,
        child: tile,
      );
    }
    return ClipRect(
      key: ValueKey(path),
      child: OverflowBox(
        alignment: Alignment.topCenter,
        minHeight: extent,
        maxHeight: extent,
        child: FadeTransition(
          // Fade the second line before the shrinking row clips the glyphs.
          opacity: exit.drive(CurveTween(curve: const Interval(.54, 1, curve: Curves.easeInQuad))),
          child: ExcludeSemantics(
            child: ExcludeFocus(child: IgnorePointer(child: tile)),
          ),
        ),
      ),
    );
  }

  Widget _dragProxy(Widget child, int index, Animation<double> animation) => AnimatedBuilder(
    animation: animation,
    child: child,
    builder: (context, child) {
      final scheme = Theme.of(context).colorScheme;
      final motion = DesktopMotion.enabled(context);
      final lift = motion ? DesktopMotion.standard.transform(animation.value) : 1.0;
      return Transform.translate(
        offset: Offset(0, motion ? -2 * lift : 0),
        child: Material(
          // The drag animation already drives both pickup and release.
          animationDuration: Duration.zero,
          color: scheme.surfaceContainerLow,
          surfaceTintColor: Colors.transparent,
          shadowColor: scheme.shadow.withValues(alpha: .32),
          elevation: 5 * lift,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(10 * lift),
            side: BorderSide(color: scheme.primary.withValues(alpha: .32 * lift)),
          ),
          clipBehavior: Clip.antiAlias,
          child: child,
        ),
      );
    },
  );

  Widget _list(BuildContext context) {
    // Both lines are single-line. Give Flutter their extent up front so that a
    // scrollbar jump doesn't build every intervening tile to measure it.
    final scaler = MediaQuery.textScalerOf(context);
    final text = Theme.of(context).textTheme;
    double line(TextStyle style) => scaler.scale(style.fontSize!) * (style.height ?? 1.4);
    final extent = math.max(
      54.0,
      (line(text.bodyMedium!) + line(text.bodySmall!) + 16).ceilToDouble(),
    );
    final shrinking = _exits.isNotEmpty;
    // Only the row constraints change during removal. Reuse the visible children
    // on each tick and release them as soon as that snapshot is replaced.
    final tiles = <int, Widget>{};
    return ListenableBuilder(
      listenable: Listenable.merge(_controllers.toList()),
      builder: (context, _) => ReorderableListView.builder(
        scrollController: widget.state.queueScroll,
        buildDefaultDragHandles: false,
        itemCount: _rows.length,
        itemExtent: shrinking ? null : extent,
        itemExtentBuilder: !shrinking
            ? null
            : (i, _) {
                if (i >= _rows.length) return null;
                return extent * (_exits[_rows[i]['path']]?.value ?? 1);
              },
        proxyDecorator: _dragProxy,
        onReorderItem: _reorder,
        itemBuilder: (_, i) =>
            shrinking ? tiles.putIfAbsent(i, () => _buildRow(i, extent)) : _buildRow(i, extent),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      if (_rows.isNotEmpty) _list(context),
      IgnorePointer(
        ignoring: _paths.isNotEmpty,
        child: MotionLabel(
          _rows.isEmpty
              ? const DesktopEmpty(
                  icon: lucide.folder_up,
                  title: '拖入视频、音频或文件夹',
                  detail: '也可以点击上方的“添加文件”',
                )
              : const SizedBox.shrink(),
          alignment: Alignment.center,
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
    final tile = ListTile(
      dense: true,
      selected: _selected,
      shape: Border(bottom: BorderSide(color: colors.outlineVariant.withValues(alpha: .35))),
      selectedColor: colors.onSurface,
      selectedTileColor: colors.primary.withValues(alpha: active ? .11 : .042),
      hoverColor: colors.primary.withValues(alpha: .065),
      horizontalTitleGap: 8,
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
            ListenableBuilder(
              listenable: queue.activityUpdates,
              builder: (context, _) {
                final status = ignored ? '已忽略' : queue.activity(path, state.hold);
                final color = switch (status) {
                  '处理失败' => colors.error,
                  '已忽略' || '等待处理' => colors.onSurfaceVariant,
                  _ => colors.primary,
                };
                return MotionReveal(
                  trigger: status,
                  offset: const Offset(0, 3),
                  child: Text(
                    status,
                    style: theme.textTheme.labelMedium?.copyWith(
                      color: color,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                );
              },
            ),
          ],
        ],
      ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          FButton.icon(
            variant: .ghost,
            size: .sm,
            semanticsLabel: '只选此项',
            semanticsTooltip: '只选此项',
            onPress: state.ready ? () => queue.selectOnly(path) : null,
            child: const Icon(Icons.filter_1_outlined, size: 17),
          ),
          ReorderableDragStartListener(
            index: widget.index,
            enabled: state.ready && queue.paths.contains(path),
            child: Padding(
              padding: const EdgeInsets.all(7),
              child: MouseRegion(
                cursor: SystemMouseCursors.grab,
                child: Icon(
                  Icons.drag_indicator_rounded,
                  size: 19,
                  color: colors.onSurfaceVariant.withValues(alpha: .65),
                ),
              ),
            ),
          ),
        ],
      ),
      onTap: state.idle
          ? () => unawaited(state.run(() => state.openPreview(path, media: true)))
          : null,
    );
    return MotionRowSelection(selected: _selected, child: tile);
  }
}
