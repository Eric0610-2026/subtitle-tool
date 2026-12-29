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
  Offset? origin;
  final sourceBox = source?.findRenderObject();
  final overlayBox = navigator.overlay?.context.findRenderObject();
  if (sourceBox is RenderBox &&
      sourceBox.attached &&
      sourceBox.hasSize &&
      overlayBox is RenderBox &&
      overlayBox.attached &&
      overlayBox.hasSize) {
    origin = sourceBox.localToGlobal(sourceBox.size.center(Offset.zero), ancestor: overlayBox);
  }
  final anchor = origin;
  return showGeneralDialog<T>(
    context: context,
    pageBuilder: (_, _, _) => liveTheme ? dialog : Theme(data: theme, child: dialog),
    barrierDismissible: barrierDismissible,
    barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
    barrierColor: theme.colorScheme.scrim.withValues(alpha: .38),
    transitionDuration: DesktopMotion.duration(context, DesktopMotion.surface),
    transitionBuilder: (context, animation, _, child) {
      final progress = DesktopMotion.enabled(context) ? animation : kAlwaysCompleteAnimation;
      if (anchor == null) return transitions.FadeScaleTransition(animation: progress, child: child);
      final size = MediaQuery.sizeOf(context);
      final alignment = size.isEmpty
          ? Alignment.center
          : Alignment(2 * anchor.dx / size.width - 1, 2 * anchor.dy / size.height - 1);
      final eased = progress.drive(CurveTween(curve: DesktopMotion.standard));
      return FadeTransition(
        opacity: eased,
        child: ScaleTransition(
          alignment: alignment,
          scale: eased.drive(Tween(begin: .92, end: 1.0)),
          child: child,
        ),
      );
    },
  );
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
              onPressed: !enabled
                  ? null
                  : () => controller.isOpen ? controller.close() : controller.open(),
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
                  AnimatedRotation(
                    turns: _open ? .5 : 0,
                    duration: DesktopMotion.duration(context, DesktopMotion.content),
                    curve: DesktopMotion.settle,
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
  Widget build(BuildContext context) {
    final enabled = DesktopMotion.enabled(context);
    return Stack(
      children: [
        Positioned.fill(
          child: AnimatedAlign(
            key: ValueKey(enabled),
            duration: enabled ? DesktopMotion.content : Duration.zero,
            curve: DesktopMotion.settle,
            alignment: AlignmentDirectional(2 * index / (count - 1) - 1, 0),
            child: FractionallySizedBox(
              widthFactor: 1 / count,
              heightFactor: 1,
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
        ),
        child,
      ],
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

class _ProgressBarState extends State<DesktopProgress> {
  bool _sweeping = false;
  int _reset = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!DesktopMotion.enabled(context)) {
      _sweeping = false;
      _reset++;
    }
  }

  @override
  void didUpdateWidget(DesktopProgress oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.completion != oldWidget.completion) {
      _sweeping = widget.completion != null && DesktopMotion.enabled(context);
    }
    // Reset even if the pause and the last progress event share a frame.
    if (widget.percent < oldWidget.percent || (!widget.animate && oldWidget.animate)) _reset++;
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final color = widget.color ?? colors.primary;
    const radius = BorderRadius.all(Radius.circular(5));
    final fill = DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: radius,
        gradient: LinearGradient(
          colors: [color, Color.lerp(color, colors.surfaceContainerLow, .19)!],
        ),
      ),
    );
    return Semantics(
      value: '${widget.percent}%',
      child: Container(
        height: 7,
        width: double.infinity,
        decoration: BoxDecoration(
          color: colors.onSurface.withValues(alpha: .085),
          borderRadius: radius,
        ),
        child: AnimatedFractionallySizedBox(
          key: ValueKey(_reset),
          alignment: Alignment.centerLeft,
          widthFactor: widget.percent / 100,
          duration: widget.animate
              ? DesktopMotion.duration(context, DesktopMotion.progress)
              : Duration.zero,
          curve: DesktopMotion.settle,
          child: _sweeping
              ? fx.Animate(
                  key: ObjectKey(widget.completion),
                  effects: const [
                    fx.ShimmerEffect(
                      duration: DesktopMotion.sweep,
                      color: Color(0x66ffffff),
                      size: .5,
                      padding: 0,
                    ),
                  ],
                  onComplete: (_) {
                    if (mounted) setState(() => _sweeping = false);
                  },
                  child: fill,
                )
              : fill,
        ),
      ),
    );
  }
}

class DesktopEmpty extends StatelessWidget {
  const DesktopEmpty({super.key, required this.icon, required this.title, required this.detail});
  final lucide.LucideAnimatedIconData icon;
  final String title, detail;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final tint = colors.primary;
    return LayoutBuilder(
      builder: (context, constraints) {
        final compact = constraints.maxHeight < 205;
        final side = compact ? 46.0 : 66.0;
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(8),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox.square(
                    dimension: side,
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        Transform.rotate(
                          angle: -.17,
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(side * .28),
                              color: tint.withValues(alpha: .105),
                            ),
                          ),
                        ),
                        Transform.rotate(
                          angle: .10,
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              gradient: LinearGradient(
                                begin: Alignment.topLeft,
                                end: Alignment.bottomRight,
                                colors: [
                                  colors.surfaceContainerLow,
                                  Color.alphaBlend(
                                    tint.withValues(alpha: .09),
                                    colors.surfaceContainerLow,
                                  ),
                                ],
                              ),
                              border: Border.all(color: tint.withValues(alpha: .22)),
                              borderRadius: BorderRadius.circular(side * .26),
                              boxShadow: [
                                BoxShadow(
                                  color: tint.withValues(alpha: .08),
                                  offset: const Offset(0, 4),
                                  blurRadius: 12,
                                ),
                              ],
                            ),
                          ),
                        ),
                        Center(
                          child: MotionIcon(icon, color: tint, size: side * .55),
                        ),
                      ],
                    ),
                  ),
                  SizedBox(height: compact ? 10 : 18),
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
