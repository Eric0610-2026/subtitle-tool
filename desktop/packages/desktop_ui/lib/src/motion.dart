part of '../desktop_ui.dart';

abstract final class DesktopMotion {
  static const feedback = Duration(milliseconds: 120);
  static const content = Duration(milliseconds: 185);
  static const surface = Duration(milliseconds: 230);
  static const progress = Duration(milliseconds: 145);
  static const stagger = Duration(milliseconds: 25);
  static const sweep = Duration(milliseconds: 400);
  static const settle = Curves.easeOutCubic;
  static const standard = Curves.easeInOutCubic;
  // Keep the fully legible ends of a page turn. Only the middle needs two
  // sets of glyphs on screen, especially in aligned columns of subtitles.
  static const _crossFade = Interval(.30, .70, curve: Cubic(.62, 0, .38, 1));
  // Only use overshoot for geometry, never opacity, progress or layout factors.
  static const _land = Cubic(.22, 1.28, .4, 1);
  static const _press = FTappableMotion(
    bounceDownDuration: Duration(milliseconds: 64),
    bounceUpDuration: Duration(milliseconds: 210),
    bounceDownCurve: Curves.easeOutCubic,
    // Forui plays the release backwards. Its pixel floor also caps scale at 1.
    bounceUpCurve: FlippedCurve(Cubic(.22, 1.64, .4, 1)),
    bounceFloor: null,
  );
  static final _spring = SpringDescription.withDurationAndBounce(
    duration: const Duration(milliseconds: 205),
    bounce: .25,
  );

  static bool enabled(BuildContext context) =>
      !MediaQuery.disableAnimationsOf(context) && !MediaQuery.reduceMotionOf(context);

  /// A kept-alive page should reflect updates immediately when it reappears.
  static bool active(BuildContext context) =>
      enabled(context) && TickerMode.valuesOf(context).enabled;

  static Duration duration(BuildContext context, Duration duration) =>
      enabled(context) ? duration : Duration.zero;
}

/// Position and velocity survive retargeting, even on consecutive mouse clicks.
class _SpringMotion extends StatefulWidget {
  const _SpringMotion({
    super.key,
    required this.target,
    required this.builder,
    required this.child,
  });

  final double target;
  final Widget Function(double position, double velocity, Widget child) builder;
  final Widget child;

  @override
  State<_SpringMotion> createState() => _SpringMotionState();
}

class _SpringMotionState extends State<_SpringMotion> with SingleTickerProviderStateMixin {
  late final _position = AnimationController.unbounded(vsync: this, value: widget.target);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.active(context)) _position.value = widget.target;
  }

  @override
  void didUpdateWidget(_SpringMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.target == oldWidget.target) return;
    if (!DesktopMotion.active(context)) {
      _position.value = widget.target;
      return;
    }
    _position.animateWith(
      SpringSimulation(
        DesktopMotion._spring,
        _position.value,
        widget.target,
        _position.velocity,
        tolerance: const Tolerance(distance: .0006, velocity: .02),
        snapToEnd: true,
      ),
    );
  }

  @override
  void dispose() {
    _position.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    animation: _position,
    builder: (_, child) => widget.builder(_position.value, _position.velocity, child!),
    child: widget.child,
  );
}

/// Selection lives on the row edge, independent of the checkbox's hit target.
/// Rows built lazily or moved by the list start at their actual selection.
class MotionRowSelection extends StatelessWidget {
  const MotionRowSelection({super.key, required this.selected, required this.child});
  final bool selected;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.primary;
    return Stack(
      fit: StackFit.passthrough,
      children: [
        child,
        PositionedDirectional(
          start: 4,
          top: 0,
          bottom: 0,
          width: 3,
          child: IgnorePointer(
            child: Center(
              child: _SpringMotion(
                target: selected ? 1 : 0,
                builder: (position, _, marker) {
                  if (position <= 0) return const SizedBox.shrink();
                  return Transform.scale(
                    scaleY: position,
                    scaleX: 1 + .3 * (1 - position),
                    child: marker,
                  );
                },
                child: Container(
                  height: 28,
                  decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2)),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

/// Animates the current content in place, keeping its scroll and focus state alive.
class MotionReveal extends StatefulWidget {
  const MotionReveal({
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
  State<MotionReveal> createState() => _MotionRevealState();
}

class _MotionRevealState extends State<MotionReveal> {
  // Animate owns and disposes the controller. Replay in place so the editor
  // retains its focus, selection and scroll position across page changes.
  AnimationController? _reveal;
  late final bool _animated = widget.onMount || widget.trigger != null;
  late Offset _offset = widget.offset;

  @override
  void didUpdateWidget(MotionReveal oldWidget) {
    super.didUpdateWidget(oldWidget);
    // A burst of edits can update the content while it is still landing. Keep
    // its current trajectory instead of repeatedly kicking the text sideways.
    if (widget.trigger != oldWidget.trigger &&
        DesktopMotion.enabled(context) &&
        _reveal?.isAnimating != true) {
      _offset = widget.offset;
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
            if (widget.onMount && DesktopMotion.enabled(context)) {
              controller.forward();
            } else {
              controller.value = 1;
            }
          },
          value: DesktopMotion.enabled(context) ? null : 1,
          effects: [
            fx.FadeEffect(
              begin: widget.initialOpacity,
              duration: DesktopMotion.content,
              curve: DesktopMotion.settle,
            ),
            fx.MoveEffect(begin: _offset, curve: DesktopMotion._land, transformHitTests: false),
          ],
          child: widget.child,
        );
}

/// Both pages share one timeline. Reversing a half-finished switch reverses
/// that same pair, so their opacities still add up to one at every frame.
class PageMotion extends StatefulWidget {
  const PageMotion({super.key, required this.child, this.direction, this.placeholder = false});

  final Widget child;
  final int? direction;
  final bool placeholder;

  @override
  State<PageMotion> createState() => _PageMotionState();
}

class _PageMotionState extends State<PageMotion> with SingleTickerProviderStateMixin {
  late final AnimationController _timeline;
  Widget? _previous;
  bool _forward = true;
  bool _horizontal = false;

  @override
  void initState() {
    super.initState();
    _timeline = AnimationController(vsync: this, duration: DesktopMotion.content);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.enabled(context) && _previous != null) {
      _timeline.stop();
      _previous = null;
    }
  }

  @override
  void didUpdateWidget(PageMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (Widget.canUpdate(widget.child, oldWidget.child) || !DesktopMotion.enabled(context)) return;

    final previous = _previous;
    final returning = previous != null && Widget.canUpdate(widget.child, previous);
    if (returning) {
      _forward = !_forward;
    } else {
      final horizontal = widget.direction != null && !widget.placeholder && !oldWidget.placeholder;
      final forward = !horizontal || widget.direction! >= 0;
      // A second change before the new page is legible can replace just that
      // layer. Restarting would flash the intermediate page at full opacity.
      final elapsed = _forward ? _timeline.value : 1 - _timeline.value;
      if (previous != null && elapsed < .5 && horizontal == _horizontal && forward == _forward) {
        return;
      }
      _horizontal = horizontal;
      _forward = forward;
    }
    _previous = oldWidget.child;
    final transition = _forward
        ? _timeline.forward(from: returning ? null : 0)
        : _timeline.reverse(from: returning ? null : 1);
    transition.then((_) {
      if (mounted && !_timeline.isAnimating && _previous != null) {
        setState(() => _previous = null);
      }
    });
  }

  @override
  void dispose() {
    _timeline.dispose();
    super.dispose();
  }

  Widget _layer(Widget page, bool outgoing) {
    final primary = _forward != outgoing;
    return PageMotionLayer(
      key: ValueKey((page.runtimeType, page.key)),
      primary: primary && _previous != null ? _timeline.view : kAlwaysCompleteAnimation,
      secondary: !primary && _previous != null ? _timeline.view : kAlwaysDismissedAnimation,
      horizontal: _horizontal,
      outgoing: outgoing,
      child: page,
    );
  }

  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      if (_previous != null && _forward) _layer(_previous!, true),
      _layer(widget.child, false),
      if (_previous != null && !_forward) _layer(_previous!, true),
    ],
  );
}

/// The same Material transition for transient content and kept-alive tabs.
/// Leave ink and hover visible on the Material surface behind the page.
class PageMotionLayer extends StatelessWidget {
  const PageMotionLayer({
    super.key,
    required this.primary,
    required this.secondary,
    required this.horizontal,
    required this.outgoing,
    required this.child,
  });

  final Animation<double> primary, secondary;
  final bool horizontal, outgoing;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final content = TickerMode(enabled: !outgoing, child: child);
    return ExcludeSemantics(
      excluding: outgoing,
      child: ExcludeFocus(
        excluding: outgoing,
        child: IgnorePointer(
          ignoring: outgoing,
          child: LayoutBuilder(
            builder: (context, bounds) {
              final travel = math.min(24.0, bounds.maxWidth * .038);
              final shrink = math.min(.016, 12 / bounds.biggest.longestSide);
              final rtl = Directionality.of(context) == TextDirection.rtl;
              return AnimatedBuilder(
                animation: Listenable.merge([primary, secondary]),
                child: content,
                builder: (context, child) {
                  final right = primary.status.isAnimating;
                  final moving = right || secondary.status.isAnimating;
                  final t = right ? primary.value : secondary.value;
                  final fade = DesktopMotion._crossFade.transform(t);
                  final opacity = moving ? (right ? fade : 1 - fade) : (outgoing ? 0.0 : 1.0);
                  // Move fastest while nearly transparent, then decelerate into place.
                  final displacement = moving
                      ? Curves.easeInQuad.transform(right ? 1 - t : t)
                      : 0.0;
                  final page = Opacity(opacity: opacity, child: child);
                  if (!horizontal) {
                    return Transform.scale(scale: 1 - shrink * displacement, child: page);
                  }
                  final sign = right != rtl ? 1 : -1;
                  return Transform.translate(
                    offset: Offset(sign * travel * displacement, 0),
                    child: page,
                  );
                },
              );
            },
          ),
        ),
      ),
    );
  }
}

Widget fadeScale(Widget child, Animation<double> animation) =>
    transitions.FadeScaleTransition(animation: animation, child: child);

/// Keep a single outgoing label, even if multiple status events arrive in
/// one transition. Only the current child can be read, focused or pressed.
class MotionLabel extends StatelessWidget {
  const MotionLabel(this.child, {super.key, this.alignment = Alignment.centerLeft});

  final Widget child;
  final Alignment alignment;

  @override
  Widget build(BuildContext context) {
    if (!DesktopMotion.enabled(context)) return child;
    return AnimatedSwitcher(
      duration: DesktopMotion.content,
      reverseDuration: DesktopMotion.feedback,
      transitionBuilder: fadeScale,
      layoutBuilder: (current, previous) => _switchLayout(current, previous, alignment),
      child: child,
    );
  }
}

Widget _switchLayout(Widget? current, List<Widget> previous, Alignment alignment) {
  if (current == null && previous.isEmpty) return const SizedBox.shrink();
  return Stack(
    alignment: alignment,
    children: [
      if (previous.isNotEmpty)
        ExcludeSemantics(
          child: ExcludeFocus(child: IgnorePointer(child: previous.last)),
        ),
      ?current,
    ],
  );
}

/// Reverse the existing expansion if a status row reappears while closing.
/// This also avoids mounting two copies of a row with the same focus node.
class MotionSection extends StatefulWidget {
  const MotionSection({super.key, required this.child});
  final Widget? child;

  @override
  State<MotionSection> createState() => _MotionSectionState();
}

class _MotionSectionState extends State<MotionSection> with SingleTickerProviderStateMixin {
  late final AnimationController _controller;
  late final _extent = _controller.drive(CurveTween(curve: DesktopMotion.standard));
  Widget? _leaving;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: DesktopMotion.content,
      reverseDuration: DesktopMotion.feedback,
      value: widget.child == null ? 0 : 1,
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.enabled(context)) {
      _controller.value = widget.child == null ? 0 : 1;
      _leaving = null;
    }
  }

  @override
  void didUpdateWidget(MotionSection oldWidget) {
    super.didUpdateWidget(oldWidget);
    if ((oldWidget.child == null) == (widget.child == null)) return;
    _leaving = null;
    if (!DesktopMotion.enabled(context)) {
      _controller.value = widget.child == null ? 0 : 1;
    } else if (widget.child != null) {
      _controller.forward();
    } else {
      _leaving = oldWidget.child;
      _controller.reverse().then((_) {
        if (mounted && _leaving != null) setState(() => _leaving = null);
      });
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final content = widget.child ?? _leaving;
    if (content == null) return const SizedBox.shrink();
    final leaving = widget.child == null;
    return SizeTransition(
      alignment: Alignment.topLeft,
      sizeFactor: _extent,
      child: FadeTransition(
        opacity: _controller,
        child: ExcludeSemantics(
          excluding: leaving,
          child: ExcludeFocus(
            excluding: leaving,
            child: IgnorePointer(ignoring: leaving, child: content),
          ),
        ),
      ),
    );
  }
}

class MotionPlayPause extends StatelessWidget {
  const MotionPlayPause({super.key, required this.pause, this.size = 16});
  final bool pause;
  final double size;

  @override
  Widget build(BuildContext context) {
    final enabled = DesktopMotion.enabled(context);
    return TweenAnimationBuilder<double>(
      key: ValueKey(enabled),
      tween: Tween(end: pause ? 1 : 0),
      duration: enabled ? DesktopMotion.content : Duration.zero,
      curve: DesktopMotion.standard,
      builder: (_, progress, _) => AnimatedIcon(
        icon: AnimatedIcons.play_pause,
        progress: AlwaysStoppedAnimation(progress),
        size: size,
      ),
    );
  }
}

/// Lucide's hover trigger runs just once. Replacing only the icon stops an
/// in-flight hover immediately when Windows turns off animations.
class MotionIcon extends StatelessWidget {
  const MotionIcon(this.icon, {super.key, required this.color, this.size = 19});

  final lucide.LucideAnimatedIconData icon;

  // flutter_lucide_animated 0.0.4 splits polylines on every space. Some of
  // its icons ship unpaired coordinates, dropping arrowheads. SVG paths
  // support both space- and comma-separated point pairs after a move.
  static final _normalized = Expando<lucide.LucideAnimatedIconData>();

  static lucide.LucideAnimatedIconData _drawable(lucide.LucideAnimatedIconData icon) {
    if (!icon.elements.any((e) => e is lucide.PolylineElement || e is lucide.PolygonElement)) {
      return icon;
    }
    return lucide.LucideAnimatedIconData(
      name: icon.name,
      viewBoxWidth: icon.viewBoxWidth,
      viewBoxHeight: icon.viewBoxHeight,
      strokeWidth: icon.strokeWidth,
      animation: icon.animation,
      elements: [
        for (final element in icon.elements)
          switch (element) {
            lucide.PolylineElement(:final points) => lucide.PathElement(
              d: 'M$points',
              animation: element.animation,
            ),
            lucide.PolygonElement(:final points) => lucide.PathElement(
              d: 'M$points Z',
              animation: element.animation,
            ),
            _ => element,
          },
      ],
    );
  }

  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) {
    final enabled = DesktopMotion.enabled(context);
    return lucide.LucideAnimatedIcon(
      key: ValueKey(enabled),
      icon: _normalized[icon] ??= _drawable(icon),
      color: color,
      size: size,
      trigger: enabled ? lucide.AnimationTrigger.onHover : lucide.AnimationTrigger.manual,
    );
  }
}

class PanelEntrance extends StatefulWidget {
  const PanelEntrance({super.key, required this.step, required this.child});
  final int step;
  final Widget child;
  @override
  State<PanelEntrance> createState() => _PanelEntranceState();
}

class _PanelEntranceState extends State<PanelEntrance> {
  bool _skipEntrance = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.enabled(context)) _skipEntrance = true;
  }

  @override
  Widget build(BuildContext context) {
    final step = widget.step;
    final delay = DesktopMotion.stagger * step;
    return fx.Animate(
      autoPlay: !_skipEntrance,
      value: _skipEntrance ? 1 : null,
      effects: [
        fx.FadeEffect(
          begin: .65,
          end: 1,
          delay: delay,
          duration: DesktopMotion.content,
          curve: DesktopMotion.settle,
        ),
        if (step > 0)
          fx.MoveEffect(
            begin: const Offset(0, 5),
            end: Offset.zero,
            delay: delay,
            duration: DesktopMotion.content,
            curve: DesktopMotion._land,
            transformHitTests: false,
          ),
      ],
      child: widget.child,
    );
  }
}
