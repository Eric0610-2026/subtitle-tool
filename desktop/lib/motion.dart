part of 'main.dart';

abstract final class _Motion {
  static const feedback = Duration(milliseconds: 120);
  static const content = Duration(milliseconds: 185);
  static const surface = Duration(milliseconds: 230);
  static const progress = Duration(milliseconds: 145);
  static const stagger = Duration(milliseconds: 25);
  static const sweep = Duration(milliseconds: 400);
  static const settle = Curves.easeOutCubic;
  static const standard = Curves.easeInOutCubic;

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

class _MotionRevealState extends State<_MotionReveal> {
  // Animate owns and disposes the controller. Replay in place so the editor
  // retains its focus, selection and scroll position across page changes.
  AnimationController? _reveal;
  late final bool _animated = widget.onMount || widget.trigger != null;

  @override
  void didUpdateWidget(_MotionReveal oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.trigger != oldWidget.trigger && _Motion.enabled(context)) {
      _reveal?.forward(from: 0);
    }
  }

  @override
  Widget build(BuildContext context) => !_animated
      ? widget.child
      : fx.Animate(
          autoPlay: false,
          onInit: (controller) {
            _reveal = controller;
            if (widget.onMount && _Motion.enabled(context)) {
              controller.forward();
            } else {
              controller.value = 1;
            }
          },
          value: _Motion.enabled(context) ? null : 1,
          effects: [
            fx.FadeEffect(
              begin: widget.initialOpacity,
              duration: _Motion.content,
              curve: _Motion.settle,
            ),
            fx.MoveEffect(begin: widget.offset, transformHitTests: false),
          ],
          child: widget.child,
        );
}

/// Use Material page transitions but mount at most one outgoing page. Rapid
/// empty/table/empty changes must never attach two lists to one scroll controller.
class _PageMotion extends StatefulWidget {
  const _PageMotion({required this.child, this.direction, this.placeholder = false});

  final Widget child;
  final int? direction;
  final bool placeholder;

  @override
  State<_PageMotion> createState() => _PageMotionState();
}

class _PageMotionState extends State<_PageMotion> {
  int _page = 0;
  bool _placeholder = false;

  @override
  void didUpdateWidget(_PageMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!Widget.canUpdate(widget.child, oldWidget.child)) {
      _page++;
      _placeholder = widget.placeholder || oldWidget.placeholder;
    }
  }

  @override
  Widget build(BuildContext context) {
    final motion = _Motion.enabled(context);
    final shared = widget.direction != null && !_placeholder;
    return transitions.PageTransitionSwitcher(
      duration: motion ? _Motion.content : Duration.zero,
      reverse: shared && widget.direction! < 0,
      layoutBuilder: (pages) => Stack(fit: StackFit.expand, children: pages),
      transitionBuilder: (page, primary, secondary) {
        final outgoing = page.key != ValueKey(_page);
        if (outgoing && (!motion || page.key != ValueKey(_page - 1))) {
          return const SizedBox.shrink();
        }
        final enter = motion ? primary : kAlwaysCompleteAnimation;
        final exit = motion ? secondary : kAlwaysDismissedAnimation;
        return ExcludeSemantics(
          excluding: outgoing,
          child: ExcludeFocus(
            excluding: outgoing,
            child: IgnorePointer(
              ignoring: outgoing,
              child: shared
                  ? transitions.SharedAxisTransition(
                      animation: enter,
                      secondaryAnimation: exit,
                      transitionType: transitions.SharedAxisTransitionType.horizontal,
                      fillColor: Colors.transparent,
                      child: page,
                    )
                  : transitions.FadeThroughTransition(
                      animation: enter,
                      secondaryAnimation: exit,
                      // The panel/dialog directly behind the switcher already
                      // paints the surface. An opaque fill here would sit above
                      // the dialog's Material and hide ListTile ink/hover.
                      fillColor: Colors.transparent,
                      child: page,
                    ),
            ),
          ),
        );
      },
      child: KeyedSubtree(key: ValueKey(_page), child: widget.child),
    );
  }
}

Widget _fadeScale(Widget child, Animation<double> animation) =>
    transitions.FadeScaleTransition(animation: animation, child: child);

/// Lucide's hover trigger runs just once. Replacing only the icon stops an
/// in-flight hover immediately when Windows turns off animations.
class _MotionIcon extends StatelessWidget {
  const _MotionIcon(this.icon, {required this.color, this.size = 19});

  final lucide.LucideAnimatedIconData icon;
  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) {
    final enabled = _Motion.enabled(context);
    return lucide.LucideAnimatedIcon(
      key: ValueKey(enabled),
      icon: icon,
      color: color,
      size: size,
      trigger: enabled ? lucide.AnimationTrigger.onHover : lucide.AnimationTrigger.manual,
    );
  }
}
