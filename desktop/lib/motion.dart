part of 'main.dart';

abstract final class _Motion {
  static const feedback = Duration(milliseconds: 120);
  static const content = Duration(milliseconds: 185);
  static const surface = Duration(milliseconds: 230);
  static const progress = Duration(milliseconds: 145);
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
