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

  static bool enabled(BuildContext context) =>
      !MediaQuery.disableAnimationsOf(context) && !MediaQuery.reduceMotionOf(context);

  static Duration duration(BuildContext context, Duration duration) =>
      enabled(context) ? duration : Duration.zero;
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

  @override
  void didUpdateWidget(MotionReveal oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.trigger != oldWidget.trigger && DesktopMotion.enabled(context)) {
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
            fx.MoveEffect(begin: widget.offset, transformHitTests: false),
          ],
          child: widget.child,
        );
}

/// Use Material page transitions but mount at most one outgoing page. Rapid
/// empty/table/empty changes must never attach two lists to one scroll controller.
class PageMotion extends StatefulWidget {
  const PageMotion({super.key, required this.child, this.direction, this.placeholder = false});

  final Widget child;
  final int? direction;
  final bool placeholder;

  @override
  State<PageMotion> createState() => _PageMotionState();
}

class _PageMotionState extends State<PageMotion> {
  int _page = 0;
  bool _placeholder = false;
  bool _settled = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // The switcher keeps its previous controllers until their original
    // durations expire. Never show them again when motion is re-enabled.
    if (!DesktopMotion.enabled(context)) _settled = true;
  }

  @override
  void didUpdateWidget(PageMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!Widget.canUpdate(widget.child, oldWidget.child)) {
      _page++;
      _placeholder = widget.placeholder || oldWidget.placeholder;
      _settled = !DesktopMotion.enabled(context);
    }
  }

  @override
  Widget build(BuildContext context) {
    final motion = !_settled;
    final shared = widget.direction != null && !_placeholder;
    return transitions.PageTransitionSwitcher(
      duration: motion ? DesktopMotion.content : Duration.zero,
      reverse: shared && widget.direction! < 0,
      layoutBuilder: (pages) => Stack(fit: StackFit.expand, children: pages),
      transitionBuilder: (page, primary, secondary) {
        final outgoing = page.key != ValueKey(_page);
        if (outgoing && (!motion || page.key != ValueKey(_page - 1))) {
          return const SizedBox.shrink();
        }
        return PageMotionLayer(
          primary: motion ? primary : kAlwaysCompleteAnimation,
          secondary: motion ? secondary : kAlwaysDismissedAnimation,
          horizontal: shared,
          outgoing: outgoing,
          child: page,
        );
      },
      child: KeyedSubtree(key: ValueKey(_page), child: widget.child),
    );
  }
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
    // SharedAxisTransition fades the old page out over 0-30% and the new page
    // in over 70-100%, leaving the whole body blank in between. Keep the same
    // horizontal travel and timing, but use complementary opacity curves so
    // one page stays visible throughout the transition.
    return ExcludeSemantics(
      excluding: outgoing,
      child: ExcludeFocus(
        excluding: outgoing,
        child: IgnorePointer(
          ignoring: outgoing,
          child: AnimatedBuilder(
            animation: Listenable.merge([primary, secondary]),
            child: content,
            builder: (context, child) {
              final movingPrimary =
                  primary.status == AnimationStatus.forward ||
                  primary.status == AnimationStatus.reverse;
              final movingSecondary =
                  secondary.status == AnimationStatus.forward ||
                  secondary.status == AnimationStatus.reverse;
              var visibility = outgoing ? 0.0 : 1.0;
              var travel = 0.0;
              if (movingPrimary || movingSecondary) {
                final incoming = movingPrimary;
                final raw = incoming ? primary.value : secondary.value;
                final progress = Curves.easeInOutCubic.transform(raw);
                visibility = incoming ? progress : 1 - progress;
                travel = (incoming ? 1 - progress : progress) * 24;
                if (!incoming) travel = -travel;
              }
              final result = Opacity(opacity: visibility, child: child);
              if (horizontal) {
                return Transform.translate(
                  offset: Offset(travel, 0),
                  child: result,
                );
              }
              return Transform.scale(scale: .985 + visibility * .015, child: result);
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

/// Expand an optional row without moving the rest of the panel in one frame.
class MotionSection extends StatelessWidget {
  const MotionSection({super.key, required this.child});
  final Widget? child;

  @override
  Widget build(BuildContext context) {
    if (!DesktopMotion.enabled(context)) return child ?? const SizedBox.shrink();
    return AnimatedSwitcher(
      duration: DesktopMotion.content,
      reverseDuration: DesktopMotion.feedback,
      switchInCurve: DesktopMotion.settle,
      switchOutCurve: DesktopMotion.standard,
      layoutBuilder: (current, previous) => _switchLayout(current, previous, Alignment.topLeft),
      transitionBuilder: _expand,
      child: child,
    );
  }

  static Widget _expand(Widget child, Animation<double> animation) => SizeTransition(
    alignment: Alignment.topLeft,
    sizeFactor: animation,
    child: FadeTransition(opacity: animation, child: child),
  );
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
            curve: DesktopMotion.settle,
          ),
      ],
      child: widget.child,
    );
  }
}
