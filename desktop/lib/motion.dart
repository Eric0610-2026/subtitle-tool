part of 'main.dart';

abstract final class _Motion {
  static const feedback = Duration(milliseconds: 120);
  static const content = Duration(milliseconds: 185);
  static const surface = Duration(milliseconds: 230);
  static const progress = Duration(milliseconds: 145);
  static const stagger = Duration(milliseconds: 25);
  static const sweep = Duration(milliseconds: 400);
  static const settle = Cubic(.22, .72, .22, 1);
  static const standard = Cubic(.3, 0, .25, 1);

  static bool enabled(BuildContext context) => !MediaQuery.disableAnimationsOf(context);

  static Duration duration(BuildContext context, Duration duration) =>
      enabled(context) ? duration : Duration.zero;
}

/// Animates the current content in place, keeping its scroll and focus state alive.
class _MotionReveal extends StatefulWidget {
  const _MotionReveal({
    super.key,
    this.trigger,
    this.onMount = false,
    this.offset = const Offset(0, 5),
    this.initialOpacity = .82,
    required this.child,
  });

  final Object? trigger;
  final bool onMount;
  final Offset offset;
  final double initialOpacity;
  final Widget child;

  @override
  State<_MotionReveal> createState() => _MotionRevealState();
}

class _MotionRevealState extends State<_MotionReveal> with SingleTickerProviderStateMixin {
  late final _controller = AnimationController(vsync: this, duration: _Motion.content, value: 1);
  late final _progress = _controller.drive(CurveTween(curve: _Motion.settle));
  bool _firstBuild = true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_Motion.enabled(context)) {
      _controller.value = 1;
    } else if (_firstBuild && widget.onMount) {
      _controller.forward(from: 0);
    }
    _firstBuild = false;
  }

  @override
  void didUpdateWidget(_MotionReveal oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.trigger != oldWidget.trigger && _Motion.enabled(context)) {
      _controller.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => FadeTransition(
    opacity: _progress.drive(Tween(begin: widget.initialOpacity, end: 1.0)),
    child: MatrixTransition(
      animation: _progress,
      alignment: Alignment.topLeft,
      onTransform: (value) => Matrix4.translationValues(
        widget.offset.dx * (1 - value),
        widget.offset.dy * (1 - value),
        0,
      ),
      child: widget.child,
    ),
  );
}

/// Keep only the latest outgoing page. An unbounded stack can attach several
/// subtitle lists to the same scroll controller during rapid open/clear cycles.
class _PageMotion extends StatefulWidget {
  const _PageMotion({required this.child, this.direction, this.placeholder = false});

  final Widget child;
  // Null selects the preview's fade through. Records use signed page direction.
  final int? direction;
  final bool placeholder;

  @override
  State<_PageMotion> createState() => _PageMotionState();
}

class _PageMotionState extends State<_PageMotion> with SingleTickerProviderStateMixin {
  late final _progress = AnimationController(vsync: this, duration: _Motion.content, value: 1);
  late final _backward = ReverseAnimation(_progress);
  Widget? _previous;
  bool _fadeOnly = false;
  bool _reverse = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_Motion.enabled(context)) {
      _previous = null;
      _progress.value = 1;
    }
  }

  @override
  void didUpdateWidget(_PageMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.child.key == oldWidget.child.key || !_Motion.enabled(context)) return;
    _previous = oldWidget.child;
    _fadeOnly = widget.direction != null && (oldWidget.placeholder || widget.placeholder);
    _reverse = !_fadeOnly && (widget.direction ?? 1) < 0;
    _progress.forward(from: 0).then((_) {
      if (mounted && _progress.isCompleted) setState(() => _previous = null);
    });
  }

  @override
  void dispose() {
    _progress.dispose();
    super.dispose();
  }

  Widget _page(Widget child, {required bool outgoing}) {
    // On a back navigation the old page pops and uncovers the new page.
    final motion = _reverse ? _backward : _progress;
    final usePrimary = _reverse ? outgoing : !outgoing;
    final primary = usePrimary ? motion : kAlwaysCompleteAnimation;
    final secondary = usePrimary ? kAlwaysDismissedAnimation : motion;
    final Widget transition;
    if (widget.direction == null) {
      transition = transitions.FadeThroughTransition(
        animation: primary,
        secondaryAnimation: secondary,
        fillColor: Theme.of(context).colorScheme.surfaceContainerLow,
        child: child,
      );
    } else {
      final fade = outgoing ? _backward : _progress;
      transition = FadeTransition(
        opacity: _fadeOnly
            ? fade.drive(CurveTween(curve: const Interval(.5, 1)))
            : kAlwaysCompleteAnimation,
        child: transitions.SharedAxisTransition(
          animation: _fadeOnly ? kAlwaysCompleteAnimation : primary,
          secondaryAnimation: _fadeOnly ? kAlwaysDismissedAnimation : secondary,
          transitionType: transitions.SharedAxisTransitionType.horizontal,
          fillColor: Colors.transparent,
          child: child,
        ),
      );
    }
    return ExcludeSemantics(
      key: child.key,
      excluding: outgoing,
      child: ExcludeFocus(
        excluding: outgoing,
        child: IgnorePointer(ignoring: outgoing, child: transition),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      if (_previous != null) _page(_previous!, outgoing: true),
      _page(widget.child, outgoing: false),
    ],
  );
}
