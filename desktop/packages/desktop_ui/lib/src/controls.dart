part of '../desktop_ui.dart';

Future<T?> showMotionDialog<T>(
  BuildContext context,
  Widget dialog, {
  bool liveTheme = false,
  bool barrierDismissible = false,
  BuildContext? source,
}) {
  final theme = Theme.of(context);
  final navigator = Navigator.of(context, rootNavigator: true);
  var alignment = Alignment.center;
  final sourceBox = source?.mounted == true ? source!.findRenderObject() : null;
  final overlayBox = navigator.overlay?.context.findRenderObject();
  if (sourceBox is RenderBox &&
      sourceBox.attached &&
      sourceBox.hasSize &&
      overlayBox is RenderBox &&
      overlayBox.attached &&
      overlayBox.hasSize &&
      !overlayBox.size.isEmpty) {
    final anchor = sourceBox.localToGlobal(
      sourceBox.size.center(Offset.zero),
      ancestor: overlayBox,
    );
    // Keep the same relative origin when the window is resized with the dialog open.
    if (anchor.isFinite) {
      alignment = Alignment(
        (2 * anchor.dx / overlayBox.size.width - 1).clamp(-1.0, 1.0),
        (2 * anchor.dy / overlayBox.size.height - 1).clamp(-1.0, 1.0),
      );
    }
  }
  return navigator.push<T>(
    _MotionDialogRoute<T>(
      alignment: alignment,
      pageBuilder: (_, _, _) => liveTheme ? dialog : Theme(data: theme, child: dialog),
      barrierDismissible: barrierDismissible,
      barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
      barrierColor: theme.colorScheme.scrim.withValues(alpha: .38),
      transitionDuration: DesktopMotion.duration(context, DesktopMotion.surface),
    ),
  );
}

class _MotionDialogRoute<T> extends RawDialogRoute<T> {
  _MotionDialogRoute({
    required this.alignment,
    required super.pageBuilder,
    required super.barrierDismissible,
    required super.barrierLabel,
    required super.barrierColor,
    required super.transitionDuration,
  });

  final Alignment alignment;
  late final CurvedAnimation _scale;
  late final CurvedAnimation _fade;

  @override
  Duration get reverseTransitionDuration => const Duration(milliseconds: 155);

  @override
  void install() {
    super.install();
    // CurvedAnimation retains the forward curve if a dialog is closed mid-entry.
    _scale = CurvedAnimation(
      parent: animation!,
      curve: DesktopMotion._land,
      reverseCurve: Curves.easeOutQuad,
    );
    _fade = CurvedAnimation(
      parent: animation!,
      curve: const Interval(0, .7, curve: Curves.easeOutQuad),
      reverseCurve: Curves.easeInQuad,
    );
  }

  @override
  Widget buildTransitions(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) {
    final enabled = DesktopMotion.enabled(context);
    controller?.reverseDuration = enabled ? reverseTransitionDuration : Duration.zero;
    // Changing the duration cannot stop an already running route. Finish its
    // barrier too, after build, so re-enabling motion cannot replay the dialog.
    if (!enabled && animation.status.isAnimating) {
      final status = animation.status;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final route = controller;
        if (navigator != null && route != null && route.isAnimating && route.status == status) {
          route.value = status == AnimationStatus.forward ? 1 : 0;
        }
      });
    }
    final size = MediaQuery.sizeOf(context);
    final offset = alignment.alongSize(size) - size.center(Offset.zero);
    // Limit how far the centre travels when the trigger is on a wide window's edge.
    final depth = math.min(.065, 28 / math.max(1.0, offset.distance));
    final still = animation.status.isForwardOrCompleted
        ? kAlwaysCompleteAnimation
        : kAlwaysDismissedAnimation;
    return FadeTransition(
      opacity: enabled ? _fade : still,
      child: ScaleTransition(
        alignment: alignment,
        scale: enabled ? _scale.drive(Tween(begin: 1 - depth, end: 1.0)) : kAlwaysCompleteAnimation,
        child: child,
      ),
    );
  }

  @override
  void dispose() {
    _scale.dispose();
    _fade.dispose();
    super.dispose();
  }
}

class DesktopSelect<T> extends StatefulWidget {
  const DesktopSelect({
    super.key,
    required this.value,
    required this.options,
    required this.onChanged,
    this.label,
    this.width,
    this.compact = false,
    this.display,
  });

  final T? value;
  final Map<T, String> options;
  final ValueChanged<T>? onChanged;
  final bool compact;
  final String? display;
  final String? label;
  final double? width;

  @override
  State<DesktopSelect<T>> createState() => _SelectMenuState<T>();
}

class _SelectMenuState<T> extends State<DesktopSelect<T>> {
  final _focus = FocusNode();
  bool _open = false;

  @override
  void dispose() {
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final label = widget.label;
    final compact = widget.compact;
    final enabled = widget.onChanged != null && widget.options.isNotEmpty;
    final current = widget.display ?? widget.options[widget.value] ?? '请选择';
    if (compact && !enabled) {
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6),
        child: Text(
          current,
          style: theme.textTheme.bodyMedium,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
      );
    }
    final menu = SizedBox(
      width: widget.width ?? double.infinity,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final menuWidth = constraints.maxWidth.clamp(148.0, 300.0).toDouble();
          return MenuAnchor(
            animated: DesktopMotion.enabled(context),
            onAnimationStatusChanged: (status) {
              final open = status.isForwardOrCompleted;
              if (mounted && open != _open) setState(() => _open = open);
            },
            childFocusNode: _focus,
            semanticLabel: label,
            alignmentOffset: const Offset(0, 5),
            clipBehavior: Clip.antiAlias,
            crossAxisUnconstrained: false,
            style: MenuStyle(
              alignment: AlignmentDirectional.bottomStart,
              backgroundColor: WidgetStatePropertyAll(colors.surfaceContainerHigh),
              surfaceTintColor: const WidgetStatePropertyAll(Colors.transparent),
              shadowColor: WidgetStatePropertyAll(colors.shadow.withValues(alpha: .24)),
              elevation: const WidgetStatePropertyAll(6),
              padding: const WidgetStatePropertyAll(EdgeInsets.all(5)),
              minimumSize: WidgetStatePropertyAll(Size(menuWidth, 0)),
              maximumSize: WidgetStatePropertyAll(Size(menuWidth, 370)),
              shape: WidgetStatePropertyAll(
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(13)),
              ),
              side: WidgetStatePropertyAll(BorderSide(color: colors.outlineVariant)),
              visualDensity: VisualDensity.standard,
            ),
            menuChildren: [
              for (final entry in widget.options.entries)
                MenuItemButton(
                  style: ButtonStyle(
                    foregroundColor: WidgetStatePropertyAll(
                      entry.key == widget.value ? colors.onSecondaryContainer : colors.onSurface,
                    ),
                    backgroundColor: WidgetStatePropertyAll(
                      entry.key == widget.value ? colors.secondaryContainer : Colors.transparent,
                    ),
                    minimumSize: WidgetStatePropertyAll(Size(menuWidth - 10, 35)),
                    padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 10)),
                    shape: WidgetStatePropertyAll(
                      RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    visualDensity: VisualDensity.standard,
                  ),
                  trailingIcon: entry.key == widget.value
                      ? const Icon(Icons.check_rounded, size: 16)
                      : null,
                  onPressed: () => widget.onChanged?.call(entry.key),
                  child: Semantics(
                    selected: entry.key == widget.value,
                    child: Text(entry.value, maxLines: 1, overflow: TextOverflow.ellipsis),
                  ),
                ),
            ],
            builder: (context, controller, _) => OutlinedButton(
              focusNode: _focus,
              style: OutlinedButton.styleFrom(
                foregroundColor: colors.onSurface,
                backgroundColor: compact ? Colors.transparent : colors.surfaceContainerLow,
                minimumSize: Size.fromHeight(label == null ? 35 : 48),
                padding: EdgeInsets.symmetric(horizontal: compact ? 6 : 11, vertical: 5),
                side: compact ? BorderSide.none : BorderSide(color: colors.outlineVariant),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              // isOpen stays true until the closing animation has finished.
              onPressed: !enabled
                  ? null
                  : () => _open && controller.isOpen ? controller.close() : controller.open(),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (label != null)
                          Text(
                            label,
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                            ),
                          ),
                        Text(
                          current,
                          style: theme.textTheme.bodyMedium,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                  SizedBox(width: compact ? 2 : 5),
                  _SpringMotion(
                    target: _open && controller.isOpen ? 1 : 0,
                    builder: (turn, _, icon) =>
                        Transform.rotate(angle: math.pi * turn, child: icon),
                    child: Icon(
                      Icons.expand_more_rounded,
                      size: 18,
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
    // Keep a stable parent for the menu overlay in the Windows accessibility tree.
    return Semantics(container: true, explicitChildNodes: true, child: menu);
  }
}

// Keep toolbar groups together at large Windows text sizes. Document and
// queue text retain the user's full text scale.
class ActionGroup extends StatelessWidget {
  const ActionGroup(this.children, {super.key, this.alignment = Alignment.centerRight});
  final List<Widget> children;
  final Alignment alignment;

  @override
  Widget build(BuildContext context) => FittedBox(
    fit: BoxFit.scaleDown,
    alignment: alignment,
    child: Row(mainAxisSize: MainAxisSize.min, spacing: 5, children: children),
  );
}

class Panel extends StatelessWidget {
  const Panel({
    super.key,
    required this.title,
    required this.icon,
    this.count,
    this.unit = '',
    this.prefix = '',
    this.actions = const [],
    required this.body,
    this.shrinkWrap = false,
    this.footer,
  });
  final String title;
  final lucide.LucideAnimatedIconData icon;
  final int? count;
  final String unit, prefix;
  final List<Widget> actions;
  final Widget body;
  final Widget? footer;
  final bool shrinkWrap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return DesktopCard(
      child: Column(
        children: [
          Container(
            constraints: const BoxConstraints(minHeight: 52),
            padding: const EdgeInsets.fromLTRB(16, 5, 10, 5),
            child: LayoutBuilder(
              builder: (context, bounds) => Row(
                children: [
                  Expanded(
                    child: ActionGroup([
                      MotionIcon(icon, color: colors.primary, size: 20),
                      const SizedBox(width: 9),
                      Text(
                        title,
                        style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700),
                      ),
                      if (count case final value?) ...[
                        const SizedBox(width: 8),
                        DecoratedBox(
                          decoration: BoxDecoration(
                            color: colors.primary.withValues(alpha: .09),
                            borderRadius: BorderRadius.circular(7),
                          ),
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                            child: DesktopCount(value, prefix: prefix, suffix: unit),
                          ),
                        ),
                      ],
                    ], alignment: Alignment.centerLeft),
                  ),
                  const SizedBox(width: 6),
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: bounds.maxWidth * .6),
                    child: ActionGroup(actions),
                  ),
                ],
              ),
            ),
          ),
          const Divider(height: 1),
          if (shrinkWrap) body else Expanded(child: body),
          if (footer != null) ...[
            const Divider(height: 1),
            Container(
              color: colors.onSurface.withValues(alpha: .018),
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              child: footer,
            ),
          ],
        ],
      ),
    );
  }
}

/// Sliding selection for an equally divided tab strip or segmented control.
class MotionSelection extends StatelessWidget {
  const MotionSelection({
    super.key,
    required this.index,
    required this.count,
    required this.child,
    this.radius = 10,
  }) : assert(count > 1 && index >= 0 && index < count);

  final int index, count;
  final double radius;
  final Widget child;

  @override
  Widget build(BuildContext context) => Stack(
    children: [
      Positioned.fill(
        child: IgnorePointer(child: LayoutBuilder(builder: _indicator)),
      ),
      child,
    ],
  );

  Widget _indicator(BuildContext context, BoxConstraints bounds) {
    final width = bounds.maxWidth / count;
    if (width == 0) return const SizedBox.shrink();
    final rtl = Directionality.of(context) == TextDirection.rtl;
    final limit = math.min(8.0, width * .08);
    return Align(
      alignment: Alignment.centerLeft,
      child: _SpringMotion(
        key: ValueKey(count),
        target: index.toDouble(),
        builder: (position, velocity, highlight) {
          // Let the trailing edge lag by a few pixels. At either end of the strip
          // the leading edge stops and the highlight compresses, never spilling out.
          final x = width * position;
          final trail = (velocity * width * .003).clamp(-limit, limit);
          final left = (x - math.max(0.0, trail)).clamp(0.0, bounds.maxWidth - width + limit);
          final right = (x + width - math.min(0.0, trail)).clamp(width - limit, bounds.maxWidth);
          return Transform.translate(
            offset: Offset(rtl ? bounds.maxWidth - right : left, 0),
            child: Transform.scale(
              alignment: Alignment.centerLeft,
              scaleX: (right - left) / width,
              child: highlight,
            ),
          );
        },
        child: SizedBox(
          width: width,
          height: bounds.maxHeight,
          child: Padding(
            padding: const EdgeInsets.all(1),
            child: DecoratedBox(
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.primary.withValues(alpha: .12),
                borderRadius: BorderRadius.circular(radius),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class DesktopCount extends StatelessWidget {
  const DesktopCount(this.value, {super.key, this.prefix = '', this.suffix = ''});
  final int value;
  final String prefix, suffix;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final label = '$prefix$value$suffix';
    final textStyle = theme.textTheme.labelMedium?.copyWith(
      fontWeight: FontWeight.w600,
      color: theme.colorScheme.primary,
    );
    if (!DesktopMotion.enabled(context)) return Text(label, style: textStyle);
    return Semantics(
      label: label,
      excludeSemantics: true,
      child: AnimatedFlipCounter(
        value: value,
        prefix: prefix,
        suffix: suffix,
        textStyle: textStyle,
        duration: DesktopMotion.content,
        curve: DesktopMotion.settle,
      ),
    );
  }
}

class DesktopProgress extends StatefulWidget {
  const DesktopProgress({
    super.key,
    required this.percent,
    required this.animate,
    this.completion,
    this.color,
  });
  final Object? completion;
  final num percent;
  final Color? color;
  final bool animate;

  @override
  State<DesktopProgress> createState() => _ProgressBarState();
}

class _ProgressBarState extends State<DesktopProgress> with TickerProviderStateMixin {
  static final _damping = SpringDescription.withDurationAndBounce(duration: DesktopMotion.progress);
  double get _target => (widget.percent / 100).clamp(0.0, 1.0);
  // A muted ticker can finish a fill only after the tab becomes visible
  // again, and would then launch a stale completion sweep.
  bool get _animate => widget.animate && DesktopMotion.active(context);
  late final _fill = AnimationController(vsync: this, value: _target);
  late final _sweep = AnimationController(vsync: this, duration: DesktopMotion.sweep, value: 1);

  void _snap() {
    if (_fill.isAnimating || _fill.value != _target) _fill.value = _target;
    if (_sweep.isAnimating || !_sweep.isCompleted) _sweep.value = 1;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_animate) _snap();
  }

  @override
  void didUpdateWidget(DesktopProgress oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_animate || widget.percent < oldWidget.percent) {
      _snap();
      return;
    }
    final changed = widget.completion != oldWidget.completion;
    if (changed) _sweep.value = 1;
    if (widget.percent > oldWidget.percent && _fill.value < _target) {
      // Critical damping preserves the current velocity across bursts without
      // bouncing past the reported value. Retargeting cancels the old future.
      _fill
          .animateWith(
            SpringSimulation(
              _damping,
              _fill.value,
              _target,
              _fill.velocity,
              tolerance: const Tolerance(distance: .0004, velocity: .02),
              snapToEnd: true,
            ),
          )
          .then((_) {
            if (mounted && widget.completion != null && _target == 1) _sweep.forward(from: 0);
          });
    } else if (changed && widget.completion != null && _target == 1 && !_fill.isAnimating) {
      _sweep.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _fill.dispose();
    _sweep.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Semantics(
      value: '${widget.percent}%',
      child: CustomPaint(
        size: const Size(double.infinity, 7),
        painter: _ProgressPaint(
          _fill,
          _sweep,
          colors,
          widget.color ?? colors.primary,
          Directionality.of(context),
        ),
      ),
    );
  }
}

// Progress events only invalidate paint. The bar never resizes the row, and
// neither the moving glint nor the completion sweep paints past its fill.
class _ProgressPaint extends CustomPainter {
  _ProgressPaint(this.fill, this.sweep, this.colors, this.color, this.direction)
    : super(repaint: Listenable.merge([fill, sweep]));

  final AnimationController fill, sweep;
  final ColorScheme colors;
  final Color color;
  final TextDirection direction;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    final paint = Paint()..color = colors.onSurface.withValues(alpha: .085);
    final radius = Radius.circular(size.height / 2);
    canvas.drawRRect(RRect.fromRectAndRadius(Offset.zero & size, radius), paint);
    final width = fill.value * size.width;
    if (width <= 0) return;
    canvas.save();
    if (direction == TextDirection.rtl) {
      canvas.translate(size.width, 0);
      canvas.scale(-1, 1);
    }
    final rect = Rect.fromLTWH(0, 0, width, size.height);
    final bar = RRect.fromRectAndRadius(rect, radius);
    paint
      ..color = Colors.white
      ..shader = LinearGradient(
        colors: [color, Color.lerp(color, colors.surfaceContainerLow, .19)!],
      ).createShader(rect);
    canvas.drawRRect(bar, paint);
    final speed = fill.velocity * size.width;
    if (speed > 0 || sweep.isAnimating) {
      final finishing = sweep.isAnimating;
      final span = finishing ? width * .28 : math.min(38.0, width * .75);
      final x = finishing ? (width + span * 2) * sweep.value - span : width - 3;
      final alpha = finishing ? .42 : .46 * speed / (speed + 110);
      paint.shader = LinearGradient(
        colors: [
          Colors.white.withValues(alpha: 0),
          Colors.white.withValues(alpha: alpha),
          Colors.white.withValues(alpha: 0),
        ],
        stops: finishing ? const [0, .5, 1] : const [0, .86, 1],
      ).createShader(Rect.fromLTRB(x - span, 0, x + (finishing ? span : 3), size.height));
      canvas.drawRRect(bar, paint);
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_ProgressPaint old) =>
      colors != old.colors ||
      color != old.color ||
      direction != old.direction ||
      fill != old.fill ||
      sweep != old.sweep;
}

class DesktopEmpty extends StatelessWidget {
  const DesktopEmpty({super.key, required this.icon, required this.title, required this.detail});
  final lucide.LucideAnimatedIconData icon;
  final String title, detail;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return LayoutBuilder(
      builder: (context, constraints) {
        final side = (constraints.maxHeight * .28).clamp(46.0, 66.0);
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(8),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _EmptyArtwork(key: ValueKey(icon.name), icon: icon, side: side),
                  SizedBox(height: side * .26),
                  Text(
                    title,
                    style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    detail,
                    style: theme.textTheme.bodySmall?.copyWith(color: colors.onSurfaceVariant),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

// Only the illustration moves. The caption and the mouse region keep their
// layout even while the two cards fan out or the window changes size.
class _EmptyArtwork extends StatefulWidget {
  const _EmptyArtwork({super.key, required this.icon, required this.side});
  final lucide.LucideAnimatedIconData icon;
  final double side;

  @override
  State<_EmptyArtwork> createState() => _EmptyArtworkState();
}

class _EmptyArtworkState extends State<_EmptyArtwork> with SingleTickerProviderStateMixin {
  late final _entrance = AnimationController(vsync: this, duration: DesktopMotion.sweep);
  bool _hovered = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.active(context)) {
      _entrance.value = 1;
    } else if (_entrance.isDismissed) {
      _entrance.forward();
    }
  }

  @override
  void dispose() {
    _entrance.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final side = widget.side;
    return RepaintBoundary(
      child: MouseRegion(
        onEnter: (_) => setState(() => _hovered = true),
        onExit: (_) => setState(() => _hovered = false),
        child: _SpringMotion(
          target: _hovered && DesktopMotion.enabled(context) ? 1 : 0,
          builder: (hover, _, icon) => AnimatedBuilder(
            animation: _entrance,
            builder: (context, child) {
              final open = DesktopMotion._land.transform(_entrance.value);
              final spread = const Interval(
                .14,
                1,
                curve: DesktopMotion._land,
              ).transform(_entrance.value);
              final lift = .08 * (1 - open) - .055 * hover;
              return CustomPaint(
                painter: _EmptyCards(colors, open, spread, hover, lift),
                child: Transform.translate(
                  offset: Offset(0, side * lift),
                  transformHitTests: false,
                  child: Transform.scale(
                    scale: .78 + .22 * open + .04 * hover,
                    transformHitTests: false,
                    child: child,
                  ),
                ),
              );
            },
            child: icon,
          ),
          child: SizedBox(
            width: side * 2.4,
            height: side,
            child: Center(
              child: MotionIcon(widget.icon, color: colors.primary, size: side * .55),
            ),
          ),
        ),
      ),
    );
  }
}

class _EmptyCards extends CustomPainter {
  const _EmptyCards(this.colors, this.open, this.spread, this.hover, this.lift);
  final ColorScheme colors;
  final double open, spread, hover, lift;

  @override
  void paint(Canvas canvas, Size size) {
    final tint = colors.primary;
    final surface = colors.surfaceContainerLow;
    final paint = Paint();
    canvas.save();
    canvas.translate(size.width / 2, size.height / 2);
    canvas.scale(size.height / 64);
    final reach = math.max(0.0, spread + hover * .23);
    // Small ink details follow the cards a fraction later, then come to rest.
    for (final sign in [-1, 1]) {
      canvas.save();
      canvas.scale(sign.toDouble());
      canvas.translate(28 + 18 * reach, -15 * reach);
      canvas.rotate(.55 * (1 - spread) + .25 * hover);
      final radius = (sign == 1 ? 6.5 : 4.5) * reach;
      final star = Path()..moveTo(0, -radius);
      star.quadraticBezierTo(0, 0, radius, 0);
      star.quadraticBezierTo(0, 0, 0, radius);
      star.quadraticBezierTo(0, 0, -radius, 0);
      star.quadraticBezierTo(0, 0, 0, -radius);
      canvas.drawPath(star, paint..color = tint.withValues(alpha: .52));
      canvas.restore();
      canvas.drawCircle(
        Offset(sign * (29 + 29 * reach), sign * 7 * reach),
        2.3 * reach,
        paint..color = tint.withValues(alpha: .28),
      );
    }

    final card = RRect.fromRectAndRadius(
      Rect.fromCenter(center: Offset.zero, width: 58, height: 58),
      const Radius.circular(16),
    );
    canvas.save();
    canvas.translate(-4 * open - 2 * hover, 1);
    canvas.rotate(-.23 * open - .10 * hover);
    canvas.drawRRect(card, paint..color = tint.withValues(alpha: .14));
    canvas.restore();
    canvas.translate(0, lift * 64);
    canvas.rotate(.09 * open - .13 * hover);
    canvas.scale(.86 + .14 * open);
    canvas.drawShadow(Path()..addRRect(card), tint.withValues(alpha: .22), 3 + 2 * hover, false);
    paint.shader = LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [surface, Color.alphaBlend(tint.withValues(alpha: .10), surface)],
    ).createShader(card.outerRect);
    canvas.drawRRect(card, paint..color = Colors.white);
    canvas.drawRRect(
      card,
      paint
        ..shader = null
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.2
        ..color = tint.withValues(alpha: .26),
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(_EmptyCards old) =>
      colors != old.colors || open != old.open || hover != old.hover || spread != old.spread;
}

Future<T?> choice<T>(
  BuildContext context,
  String title,
  String? details, {
  required Map<String, T> choices,
  String? primary,
  bool destructive = false,
  bool dismissible = true,
}) => showMotionDialog<T>(
  context,
  Builder(
    builder: (dialog) => DialogFrame(
      title: title,
      icon: destructive ? lucide.badge_alert : lucide.circle_help,
      width: 480,
      dismiss: dismissible,
      body: details == null
          ? null
          : SizedBox(
              width: double.infinity,
              child: SingleChildScrollView(child: SelectableText(details)),
            ),
      actions: [
        for (final entry in choices.entries)
          FButton(
            variant: entry.key == primary ? (destructive ? .destructive : .primary) : .outline,
            mainAxisSize: .min,
            onPress: () => Navigator.pop(dialog, entry.value),
            child: Text(entry.key),
          ),
      ],
    ),
  ),
  liveTheme: true,
  barrierDismissible: dismissible,
);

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
  final Widget? body;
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
      insetAnimationDuration: DesktopMotion.duration(context, DesktopMotion.feedback),
      insetAnimationCurve: DesktopMotion.standard,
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
                      child: MotionIcon(icon, color: colors.primary, size: 18),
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
            if (body != null) ...[
              const Divider(height: 1),
              Flexible(
                child: Padding(padding: const EdgeInsets.all(16), child: body),
              ),
            ],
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

class DesktopStatus extends StatelessWidget {
  const DesktopStatus({super.key, required this.text, required this.icon, required this.color});
  final String text;
  final IconData icon;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SizedBox(
      height: 40,
      child: Center(
        child: DecoratedBox(
          decoration: BoxDecoration(
            color: color.withValues(alpha: .10),
            borderRadius: BorderRadius.circular(9),
          ),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(icon, size: 16, color: color),
                const SizedBox(width: 5),
                Text(text, style: theme.textTheme.labelMedium?.copyWith(color: color)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
