part of '../desktop_ui.dart';

class DesktopSurface extends StatelessWidget {
  const DesktopSurface({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: const Alignment(-.35, .3),
          colors: [
            Color.alphaBlend(scheme.primary.withValues(alpha: .052), scheme.surface),
            scheme.surface,
          ],
        ),
      ),
      child: child,
    );
  }
}

class DesktopMark extends StatelessWidget {
  const DesktopMark({super.key, required this.icon, this.shadow = true});
  final lucide.LucideAnimatedIconData icon;
  final bool shadow;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(8),
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color.lerp(scheme.primary, scheme.onPrimary, .18)!, scheme.primary],
        ),
        borderRadius: BorderRadius.circular(12),
        boxShadow: !shadow
            ? null
            : [
                BoxShadow(
                  color: scheme.primary.withValues(alpha: .17),
                  blurRadius: 10,
                  offset: const Offset(0, 3),
                ),
              ],
      ),
      child: MotionIcon(icon, color: scheme.onPrimary, size: 24),
    );
  }
}

class DesktopBrand extends StatelessWidget {
  const DesktopBrand({super.key, required this.icon, required this.title});
  final lucide.LucideAnimatedIconData icon;
  final String title;
  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        DesktopMark(icon: icon),
        const SizedBox(width: 12),
        Text(
          title,
          style: Theme.of(context).textTheme.titleLarge
              ?.copyWith(fontWeight: FontWeight.w700, letterSpacing: .3),
        ),
      ],
    );
  }
}

class DesktopFooter extends StatelessWidget {
  const DesktopFooter({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLow,
        border: Border(top: BorderSide(color: scheme.outlineVariant.withValues(alpha: .75))),
      ),
      padding: const EdgeInsets.fromLTRB(20, 10, 20, 11),
      child: child,
    );
  }
}

/// Same surface for full-height panels and content-sized preference cards.
class DesktopCard extends StatelessWidget {
  const DesktopCard({super.key, required this.child, this.padding});
  final Widget child;
  final EdgeInsetsGeometry? padding;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Card(
      clipBehavior: Clip.antiAlias,
      margin: EdgeInsets.zero,
      color: colors.surfaceContainerLow,
      elevation: 1.5,
      shadowColor: colors.shadow.withValues(alpha: .12),
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: colors.outlineVariant.withValues(alpha: .8)),
      ),
      child: padding == null ? child : Padding(padding: padding!, child: child),
    );
  }
}

/// The status can shrink, but the product mark and actions stay aligned to
/// the input and card edges. Only the toolbar scales down on small windows.
class DesktopHeader extends StatelessWidget {
  const DesktopHeader({
    super.key,
    required this.icon,
    required this.title,
    required this.indicator,
    required this.actions,
  });
  final lucide.LucideAnimatedIconData icon;
  final String title;
  final Widget indicator;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 13, 20, 10),
      child: LayoutBuilder(
        builder: (context, bounds) {
          final scale = (MediaQuery.textScalerOf(context).scale(14) / 14).clamp(1.0, 1.25);
          return Row(
            children: [
              MediaQuery.withClampedTextScaling(
                maxScaleFactor: 1.25,
                child: DesktopBrand(icon: icon, title: title),
              ),
              const SizedBox(width: 16),
              Expanded(child: indicator),
              const SizedBox(width: 12),
              SizedBox(height: 20, child: VerticalDivider(color: scheme.outlineVariant)),
              const SizedBox(width: 8),
              ConstrainedBox(
                constraints: BoxConstraints(
                  maxWidth: (bounds.maxWidth - 220 * scale - 170)
                      .clamp(0.0, bounds.maxWidth)
                      .toDouble(),
                ),
                child: ActionGroup(actions),
              ),
            ],
          );
        },
      ),
    );
  }
}
