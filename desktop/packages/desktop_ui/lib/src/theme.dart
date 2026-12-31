part of '../desktop_ui.dart';

// Windows resolves missing CJK glyphs one character at a time. Without an
// explicit Simplified Chinese family, Forui's bundled Inter falls back to a mix
// of Japanese and Chinese faces with different weights, which breaks strokes at
// UI sizes. Every Material and Forui text token is pinned to this stack.
const _uiFontFamily = 'Microsoft YaHei UI';
const _uiFontFallback = ['Microsoft YaHei', 'Segoe UI', 'Segoe UI Emoji'];

const windowsUiFont = TextStyle(fontFamily: _uiFontFamily, fontFamilyFallback: _uiFontFallback);

final _hexColorPattern = RegExp(r'^#?([0-9a-fA-F]{6})$');

Color? parseHexColor(Object? value) {
  if (value is! String) return null;
  final hex = _hexColorPattern.firstMatch(value.trim())?.group(1);
  return hex == null ? null : Color(0xff000000 | int.parse(hex, radix: 16));
}

String formatHexColor(Color color) =>
    '#${(color.toARGB32() & 0xffffff).toRadixString(16).padLeft(6, '0').toUpperCase()}';

/// Both clients use the same Material and Forui palettes and text metrics.
/// Cache the two themes independently of resizing and queue rebuilds.
class DesktopThemes {
  DesktopThemes({this.overrides = const {}, this.accent});

  final Map<String, dynamic> overrides;
  final Color? accent;
  late final light = _theme(Brightness.light, 'light');
  late final dark = _theme(Brightness.dark, 'dark');
  late final lightControls = _controls(light.colorScheme);
  late final darkControls = _controls(dark.colorScheme);

  ThemeData _theme(Brightness brightness, String name) {
    final colors = overrides[name];
    Color? parse(String key) => parseHexColor(colors is Map ? colors[key] : null);
    final dark = brightness == Brightness.dark;

    final seed = parse('accent');
    var scheme =
        ColorScheme.fromSeed(
          seedColor: seed ?? const Color(0xff00776b),
          brightness: brightness,
        ).copyWith(
          primary: seed != null
              ? null
              : dark
              ? const Color(0xff66dbbf)
              : const Color(0xff007465),
          surface: parse('bg') ?? (dark ? const Color(0xff10171c) : const Color(0xfff1f5f7)),
          surfaceContainerLow: parse('card') ?? (dark ? const Color(0xff1a242b) : Colors.white),
          onSurface: parse('text') ?? (dark ? const Color(0xffe5edf1) : const Color(0xff182e36)),
          onSurfaceVariant:
              parse('text_sec') ?? (dark ? const Color(0xffa5b8c2) : const Color(0xff536b77)),
          outlineVariant:
              parse('border') ?? (dark ? const Color(0xff394951) : const Color(0xffd4dfe4)),
          error: parse('danger'),
        );
    if (accent case final accent?) {
      final custom = ColorScheme.fromSeed(seedColor: accent, brightness: brightness);
      scheme = scheme.copyWith(
        primary: custom.primary,
        onPrimary: custom.onPrimary,
        primaryContainer: custom.primaryContainer,
        onPrimaryContainer: custom.onPrimaryContainer,
        inversePrimary: custom.inversePrimary,
        secondary: custom.secondary,
        onSecondary: custom.onSecondary,
        secondaryContainer: custom.secondaryContainer,
        onSecondaryContainer: custom.onSecondaryContainer,
      );
    }
    return ThemeData(
      colorScheme: scheme,
      useMaterial3: true,
      fontFamily: _uiFontFamily,
      fontFamilyFallback: _uiFontFallback,
      visualDensity: VisualDensity.compact,
      dividerTheme: DividerThemeData(color: scheme.outlineVariant.withValues(alpha: .65)),
      checkboxTheme: CheckboxThemeData(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(5)),
        side: BorderSide(color: scheme.onSurfaceVariant.withValues(alpha: .6), width: 1.5),
      ),
      tooltipTheme: TooltipThemeData(
        waitDuration: const Duration(milliseconds: 480),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: dark ? const Color(0xff22313a) : const Color(0xff263a44),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: Colors.white.withValues(alpha: .10)),
          boxShadow: const [
            BoxShadow(color: Color(0x33000000), blurRadius: 12, offset: Offset(0, 4)),
          ],
        ),
        textStyle: const TextStyle(
          fontFamily: _uiFontFamily,
          fontFamilyFallback: _uiFontFallback,
          fontSize: 12,
          height: 1.4,
          color: Color(0xffeef4f7),
        ),
      ),
      scrollbarTheme: ScrollbarThemeData(
        thickness: const WidgetStatePropertyAll(6),
        radius: const Radius.circular(3),
        crossAxisMargin: 2,
        interactive: true,
        thumbColor: WidgetStateProperty.resolveWith(
          (states) => scheme.onSurfaceVariant.withValues(
            alpha: states.contains(WidgetState.hovered) || states.contains(WidgetState.dragged)
                ? .55
                : .28,
          ),
        ),
        trackColor: const WidgetStatePropertyAll(Colors.transparent),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          disabledForegroundColor: scheme.onSurface.withValues(alpha: dark ? .46 : .42),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
        hintStyle: TextStyle(
          fontFamily: _uiFontFamily,
          fontFamilyFallback: _uiFontFallback,
          color: scheme.onSurfaceVariant.withValues(alpha: .8),
          fontSize: 14,
        ),
        prefixIconColor: scheme.primary,
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: BorderSide(color: scheme.outlineVariant),
        ),
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
      ),
    );
  }

  FThemeData _controls(ColorScheme scheme) {
    final base = scheme.brightness == Brightness.dark ? FColors.neutralDark : FColors.neutralLight;
    final type = FTypography.inherit(colors: base, touch: false);
    TextStyle font(TextStyle style) =>
        style.copyWith(fontFamily: _uiFontFamily, fontFamilyFallback: _uiFontFallback);
    FTypeface face(FTypeface source) => FTypeface(
      fontFamily: _uiFontFamily,
      fontFamilyFallback: _uiFontFallback,
      xs3: font(source.xs3),
      xs2: font(source.xs2),
      xs: font(source.xs),
      sm: font(source.sm),
      md: font(source.md),
      lg: font(source.lg),
      xl: font(source.xl),
      xl2: font(source.xl2),
      xl3: font(source.xl3),
      xl4: font(source.xl4),
      xl5: font(source.xl5),
      xl6: font(source.xl6),
      xl7: font(source.xl7),
      xl8: font(source.xl8),
    );
    final typography = FTypography(display: face(type.display), body: face(type.body));
    final colors = base.copyWith(
      primary: scheme.primary,
      primaryForeground: scheme.onPrimary,
      secondary: Color.alphaBlend(
        scheme.primary.withValues(alpha: .12),
        scheme.surfaceContainerLow,
      ),
      secondaryForeground: scheme.onSurface,
      foreground: scheme.onSurface,
      card: scheme.surfaceContainerLow,
      border: scheme.outlineVariant,
      destructive: scheme.error,
    );
    final style = FStyle.inherit(colors: colors, typography: typography, touch: false);
    return FThemeData(
      touch: false,
      typography: typography,
      colors: colors,
      style: style.copyWith(
        tappableStyle: .delta(
          pressedEnterDuration: Duration.zero,
          pressedExitDuration: const Duration(milliseconds: 40),
          motion: DesktopMotion._press,
        ),
      ),
    );
  }
}

// Updating ThemeData every frame rebuilds even offstage queues and settings.
// Reveal the live tree under one short-lived image of this window's last frame.
class _PaletteTransition extends StatefulWidget {
  const _PaletteTransition({required this.colors, required this.child});
  final ColorScheme colors;
  final Widget child;

  @override
  State<_PaletteTransition> createState() => _PaletteTransitionState();
}

class _PaletteTransitionState extends State<_PaletteTransition>
    with SingleTickerProviderStateMixin {
  final _surface = GlobalKey();
  final _sincePress = Stopwatch();
  late final _reveal = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 310),
  );
  ui.Image? _previous;
  (Size, double, TextScaler)? _metrics;
  Offset _press = Offset.zero;
  Alignment _origin = Alignment.center;

  void _clear() {
    _reveal.stop();
    _previous?.dispose();
    _previous = null;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final metrics = (
      MediaQuery.sizeOf(context),
      MediaQuery.devicePixelRatioOf(context),
      MediaQuery.textScalerOf(context),
    );
    if (!DesktopMotion.enabled(context) || metrics != _metrics) _clear();
    _metrics = metrics;
  }

  @override
  void didUpdateWidget(_PaletteTransition oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.colors == oldWidget.colors || !DesktopMotion.enabled(context)) return;
    final box = _surface.currentContext?.findRenderObject();
    if (box is! RenderRepaintBoundary || !box.hasSize || box.size.isEmpty || box.debugNeedsPaint) {
      _clear();
      return;
    }
    final size = box.size;
    _origin = _sincePress.isRunning && _sincePress.elapsedMilliseconds < 800
        ? Alignment(
            (2 * _press.dx / size.width - 1).clamp(-1.0, 1.0),
            (2 * _press.dy / size.height - 1).clamp(-1.0, 1.0),
          )
        : Alignment.topRight;
    // Limit the temporary texture on large high-DPI monitors. On reversal,
    // capture the visible composite before releasing the preceding image.
    final ratio = math.min(
      MediaQuery.devicePixelRatioOf(context),
      math.min(4096 / size.longestSide, math.sqrt(4000000 / size.width / size.height)),
    );
    final image = box.toImageSync(pixelRatio: ratio);
    _previous?.dispose();
    _previous = image;
    _reveal.forward(from: 0).then((_) {
      if (mounted && identical(_previous, image)) setState(_clear);
    });
  }

  @override
  void dispose() {
    _clear();
    _reveal.dispose();
    super.dispose();
  }

  Shader _mask(Rect bounds, double t) {
    final farCorner = Offset(
      bounds.width * (1 + _origin.x.abs()) / 2,
      bounds.height * (1 + _origin.y.abs()) / 2,
    ).distance;
    final feather = math.min(144.0, farCorner * .14);
    final radius = farCorner + feather;
    return RadialGradient(
      center: _origin,
      radius: radius / bounds.shortestSide,
      colors: const [Colors.transparent, Colors.white],
      stops: [math.max(0.0, t - feather / radius), t],
    ).createShader(bounds);
  }

  @override
  Widget build(BuildContext context) => Listener(
    onPointerDown: (event) {
      _press = event.localPosition;
      _sincePress
        ..reset()
        ..start();
    },
    child: RepaintBoundary(
      key: _surface,
      child: Stack(
        fit: StackFit.expand,
        children: [
          widget.child,
          if (_previous case final image?)
            IgnorePointer(
              child: AnimatedBuilder(
                animation: _reveal,
                builder: (_, child) {
                  // RenderShaderMask repaints only when the callback changes.
                  // The expanding circle already accelerates in area. Start
                  // promptly, then keep the radius nearly linear across text.
                  final t = const Cubic(.15, .30, .70, .75).transform(_reveal.value);
                  return ShaderMask(
                    blendMode: BlendMode.dstIn,
                    shaderCallback: (bounds) => _mask(bounds, t),
                    child: child,
                  );
                },
                child: RawImage(image: image, fit: BoxFit.fill),
              ),
            ),
        ],
      ),
    ),
  );
}

class DesktopApp extends StatelessWidget {
  const DesktopApp({
    super.key,
    required this.title,
    required this.themes,
    required this.mode,
    required this.home,
    this.navigatorKey,
    this.messengerKey,
    this.reduceMotion = false,
  });

  final String title;
  final DesktopThemes themes;
  final ThemeMode mode;
  final Widget home;
  final GlobalKey<NavigatorState>? navigatorKey;
  final GlobalKey<ScaffoldMessengerState>? messengerKey;
  final bool reduceMotion;

  @override
  Widget build(BuildContext context) {
    final reduced = reduceMotion || !DesktopMotion.enabled(context);
    final app = MaterialApp(
      title: title,
      debugShowCheckedModeBanner: false,
      navigatorKey: navigatorKey,
      scaffoldMessengerKey: messengerKey,
      theme: themes.light,
      darkTheme: themes.dark,
      builder: (context, child) {
        final colors = Theme.of(context).colorScheme;
        return _PaletteTransition(
          colors: colors,
          child: FBasicTheme(
            data: colors.brightness == Brightness.dark ? themes.darkControls : themes.lightControls,
            accessibility: reduced
                ? FAccessibility(
                    motion: .disabled,
                    accessibleNavigation: MediaQuery.accessibleNavigationOf(context),
                    focusHighlight: true,
                  )
                : null,
            child: child!,
          ),
        );
      },
      themeMode: mode,
      // Both toolkits apply the new palette once. Only the old frame animates.
      themeAnimationStyle: AnimationStyle.noAnimation,
      home: home,
    );
    return Builder(
      builder: (context) => MediaQuery(
        data: MediaQuery.of(context).copyWith(disableAnimations: reduced),
        child: app,
      ),
    );
  }
}
