import 'package:animated_flip_counter/animated_flip_counter.dart';
import 'package:desktop_drop/desktop_drop.dart';
import 'package:desktop_ui/desktop_ui.dart'
    show
        DesktopApp,
        DesktopEmpty,
        DesktopProgress,
        DesktopSelect,
        DesktopThemes,
        FButton,
        MotionIcon,
        MotionRowSelection,
        MotionSection,
        MotionSelection,
        PageMotion;
import 'package:flutter/gestures.dart' show PointerDeviceKind;
import 'package:flutter/rendering.dart' show ShaderMaskLayer;
import 'package:flutter_lucide_animated/flutter_lucide_animated.dart' as lucide;
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:subtitle_tool/main.dart';

const _sample = '''
1
00:00:01,200 --> 00:00:04,360
今天想和你聊聊，为什么有些工具用起来特别顺手。
Today I want to talk about why some tools feel effortless to use.
''';

class _ReviewState extends DesktopState {
  final calls = <(String, List<dynamic>)>[];
  final targets = <String?>[];
  bool conflict = false;

  @override
  Future<String?> chooseSubtitleFile(String name) async => targets.removeAt(0);

  @override
  Future<dynamic> call(String command, [List<dynamic> args = const []]) async {
    calls.add((command, args));
    switch (command) {
      case 'analyze':
        return {'blocks': (args.first as String).trim().split('\n\n')};
      case 'save_preview':
        return conflict ? {'conflict': true} : {'revision': 'v2'};
      case 'preview':
        return {'text': _sample.trim(), 'path': 'other.srt', 'revision': 'v1'};
      default:
        return {};
    }
  }
}

Future<_ReviewState> _state(
  WidgetTester tester, {
  required bool reduceMotion,
  Size size = const Size(1280, 880),
  double textScale = 1,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  final state = _ReviewState()
    ..initial = {
      'languages': const {'zh': '中文', 'en': '英语'},
      'media': const ['.mp4', '.wav'],
      'videos': const ['.mp4'],
    }
    ..ready = true
    ..status = '就绪';
  state.queue.replace([
    {
      'path': r'D:\Videos\demo.mp4',
      'name': '示例视频.mp4',
      'size': '18.2 MB',
      'audio': false,
      'ignored': false,
      'active': false,
    },
  ]);
  state.setPreview(
    PreviewData(text: _sample.trim(), path: r'D:\Videos\demo.srt', file: r'D:\Videos\demo.srt'),
  );
  await tester.pumpWidget(
    MediaQuery(
      data: MediaQueryData(
        size: size,
        textScaler: TextScaler.linear(textScale),
        disableAnimations: reduceMotion,
      ),
      child: SubtitleApp(state: state),
    ),
  );
  await tester.pump(const Duration(milliseconds: 600));
  return state;
}

String? _font(WidgetTester tester, String text) {
  final element = tester.element(find.text(text).first);
  return DefaultTextStyle.of(element).style.fontFamily;
}

void main() {
  testWidgets('theme reveal repaints, preserves live input and releases snapshots', (tester) async {
    final themes = DesktopThemes();
    final editor = TextEditingController(text: '草稿');
    addTearDown(editor.dispose);
    var taps = 0;
    Future<void> show(
      ThemeMode mode, {
      bool reduced = false,
      double ratio = 1,
      double width = 800,
    }) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(size: Size(width, 600), devicePixelRatio: ratio),
        child: DesktopApp(
          title: '外观',
          themes: themes,
          mode: mode,
          reduceMotion: reduced,
          home: Scaffold(
            body: Column(
              children: [
                TextField(controller: editor),
                TextButton(onPressed: () => taps++, child: const Text('切换')),
              ],
            ),
          ),
        ),
      ),
    );
    final snapshot = find.byType(RawImage);
    await show(ThemeMode.light);
    await tester.pumpAndSettle();
    expect(snapshot, findsNothing);
    final field = tester.element(find.byType(TextField));
    await tester.tap(find.text('切换'));
    await tester.pumpAndSettle();
    await show(ThemeMode.dark);
    expect(Theme.of(field).brightness, Brightness.dark);
    final first = tester.widget<RawImage>(snapshot).image!;
    expect(first.width, 800);
    final mask = find.ancestor(of: snapshot, matching: find.byType(ShaderMask));
    Shader? shader() => (tester.renderObject(mask).debugLayer as ShaderMaskLayer).shader;
    await tester.pump(const Duration(milliseconds: 90));
    // The reveal must keep painting even when the live page is completely still.
    final earlier = shader();
    await tester.pump(const Duration(milliseconds: 60));
    expect(shader(), isNot(same(earlier)));
    await tester.tap(find.text('切换'));
    expect(taps, 2);
    await show(ThemeMode.light);
    expect(snapshot, findsOneWidget);
    final second = tester.widget<RawImage>(snapshot).image!;
    expect(second, isNot(same(first)));
    expect(first.debugDisposed, isTrue);
    await tester.enterText(find.byType(TextField), '切换中编辑');
    await show(ThemeMode.light, reduced: true);
    expect(snapshot, findsNothing);
    expect(second.debugDisposed, isTrue);
    await show(ThemeMode.dark, reduced: true);
    expect(snapshot, findsNothing);
    await show(ThemeMode.dark);
    expect(snapshot, findsNothing);
    await tester.pumpAndSettle();
    await show(ThemeMode.light);
    expect(snapshot, findsOneWidget);
    await show(ThemeMode.light, ratio: 4);
    expect(snapshot, findsNothing);
    expect(tester.element(find.byType(TextField)), same(field));
    expect(editor.text, '切换中编辑');
    await show(ThemeMode.dark, ratio: 4);
    final large = tester.widget<RawImage>(snapshot).image!;
    // 800 × 600 at 4x would require 7.68 MP. Allow for rounded pixel edges.
    expect(large.width * large.height, inInclusiveRange(3900000, 4010000));
    await show(ThemeMode.dark, ratio: 4, width: 720);
    expect(snapshot, findsNothing);
    expect(large.debugDisposed, isTrue);
    await show(ThemeMode.light, ratio: 4, width: 720);
    final last = tester.widget<RawImage>(snapshot).image!;
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pump();
    expect(snapshot, findsNothing);
    expect(last.debugDisposed, isTrue);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('progress retargets in paint and only a new completion sweeps the full bar', (
    tester,
  ) async {
    Future<void> show(
      int pct, {
      bool animate = true,
      bool reduced = false,
      bool visible = true,
      int? done,
      double width = 200,
    }) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Center(
            child: SizedBox(
              width: width,
              child: TickerMode(
                enabled: visible,
                child: DesktopProgress(percent: pct, animate: animate, completion: done),
              ),
            ),
          ),
        ),
      ),
    );
    // In paint order: track, optional fill, optional highlight clipped to that fill.
    List<double> widths() {
      final canvas = TestRecordingCanvas();
      final bar = find.byType(CustomPaint);
      tester.widget<CustomPaint>(bar).painter!.paint(canvas, tester.getSize(bar));
      return [
        for (final call in canvas.invocations)
          if (call.invocation.memberName == #drawRRect)
            (call.invocation.positionalArguments.first as RRect).width,
      ];
    }

    await show(10);
    expect(widths(), [200, 20]);
    await show(40);
    await tester.pump(const Duration(milliseconds: 28));
    final moving = widths();
    expect(moving[1], inExclusiveRange(20, 80));
    expect(moving[2], moving[1]);
    await show(80);
    expect(widths()[1], closeTo(moving[1], .00001));
    var last = moving[1];
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 14));
      final width = widths()[1];
      expect(width, inInclusiveRange(last, 160));
      last = width;
    }
    expect(widths(), [200, 160]);
    await show(91);
    await tester.pump(const Duration(milliseconds: 24));
    await show(94, animate: false);
    expect(widths(), [200, 188]);
    await show(0);
    expect(widths(), [200]);
    await show(100, done: 1);
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(milliseconds: 200));
    expect(widths(), [200, 200, 200]);
    await show(100, done: 1, reduced: true);
    expect(widths(), [200, 200]);
    await show(100, done: 1);
    await tester.pump(const Duration(milliseconds: 20));
    expect(widths(), [200, 200]);
    await show(100, done: 2);
    await tester.pump(const Duration(milliseconds: 100));
    expect(widths(), [200, 200, 200]);
    await show(25, width: 120);
    expect(widths(), [120, 30]);
    await show(100, done: 3);
    await tester.pump(const Duration(milliseconds: 30));
    await show(45);
    await tester.pump(const Duration(milliseconds: 320));
    expect(widths(), [200, 90]);
    expect(tester.binding.hasScheduledFrame, isFalse);
    // A kept-alive tab can finish work without painting. Returning should
    // show the outcome immediately and never replay the old success sweep.
    await show(100, done: 4, visible: false);
    await tester.pump(const Duration(seconds: 2));
    await show(100, done: 4);
    expect(widths(), [200, 200]);
    await tester.pump(const Duration(milliseconds: 200));
    expect(widths(), [200, 200]);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets('row selection reverses without moving the hit target and mirrors in RTL', (
    tester,
  ) async {
    var taps = 0;
    Future<void> show(
      bool selected, {
      bool reduced = false,
      bool rtl = false,
      bool visible = true,
    }) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: Directionality(
          textDirection: rtl ? TextDirection.rtl : TextDirection.ltr,
          child: Align(
            alignment: Alignment.topLeft,
            child: SizedBox(
              width: 300,
              height: 56,
              child: TickerMode(
                enabled: visible,
                child: MotionRowSelection(
                  selected: selected,
                  child: GestureDetector(behavior: HitTestBehavior.opaque, onTap: () => taps++),
                ),
              ),
            ),
          ),
        ),
      ),
    );
    final mark = find.byType(DecoratedBox);
    Rect rect() => Rect.fromPoints(tester.getTopLeft(mark), tester.getBottomRight(mark));
    await show(false);
    expect(mark, findsNothing);
    await show(true);
    await tester.pump(const Duration(milliseconds: 44));
    final partial = rect();
    expect(partial.height, inExclusiveRange(0, 28));
    expect(partial.center.dy, 28);
    await show(false);
    expect(rect(), partial);
    await tester.tapAt(partial.center);
    await tester.pumpAndSettle();
    expect(taps, 1);
    expect(mark, findsNothing);
    await show(true, rtl: true, reduced: true);
    expect(rect(), const Rect.fromLTWH(293, 14, 3, 28));
    await show(true, rtl: true);
    expect(rect(), const Rect.fromLTWH(293, 14, 3, 28));
    expect(tester.binding.hasScheduledFrame, isFalse);
    await show(false, visible: false);
    await tester.pump(const Duration(seconds: 1));
    await show(false);
    expect(mark, findsNothing);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets('empty artwork settles once, lifts on hover and adapts without moving the caption', (
    tester,
  ) async {
    Future<void> show({double height = 204, bool reduced = false}) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Center(
            child: SizedBox(
              width: 280,
              height: height,
              child: const DesktopEmpty(icon: lucide.file_text, title: '空白', detail: '详情'),
            ),
          ),
        ),
      ),
    );
    final icon = find.byType(MotionIcon);
    double y() => tester.getTopLeft(icon).dy;
    await show();
    final entering = y();
    await tester.pumpAndSettle();
    final resting = y();
    expect(entering, greaterThan(resting));
    final caption = tester.getRect(find.text('空白'));
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: Offset.zero);
    await mouse.moveTo(tester.getCenter(icon));
    await tester.pumpAndSettle();
    expect(y(), lessThan(resting));
    expect(tester.getRect(find.text('空白')), caption);
    await show(reduced: true);
    expect(y(), closeTo(resting, .01));
    await mouse.removePointer();
    await tester.pumpAndSettle();
    await show(height: 206);
    expect(y(), closeTo(resting, 1));
    await tester.pumpAndSettle();
    expect(y(), closeTo(resting, 1));
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets('button release rebounds once without resizing the hit area', (tester) async {
    final themes = DesktopThemes();
    var taps = 0;
    Future<void> show({bool reduced = false}) => tester.pumpWidget(
      DesktopApp(
        title: '按钮',
        themes: themes,
        mode: ThemeMode.light,
        reduceMotion: reduced,
        home: Center(
          child: FButton(mainAxisSize: .min, onPress: () => taps++, child: const Text('开始处理')),
        ),
      ),
    );

    await show();
    final button = find.byType(FButton);
    final bounds = tester.getRect(button);
    final press = await tester.startGesture(bounds.center);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(button, paints..transform(matrix4: predicate<List<double>>((m) => m[0] < 1)));
    expect(tester.getRect(button), bounds);
    await press.up();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    expect(
      button,
      paints..transform(matrix4: predicate<List<double>>((m) => m[0] > 1 && m[0] < 1.01)),
    );
    expect(tester.getRect(button), bounds);
    expect(taps, 1);
    await tester.pumpAndSettle();
    expect(button, paintsExactlyCountTimes(#transform, 0));
    await show(reduced: true);
    final cancel = await tester.startGesture(bounds.center);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(button, paintsExactlyCountTimes(#transform, 0));
    await cancel.cancel();
    await tester.pumpAndSettle();
    expect(taps, 1);
  });

  testWidgets('a menu can reopen during dismissal and still selects once', (tester) async {
    final selected = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Center(
            child: DesktopSelect<int>(
              value: 1,
              width: 180,
              options: const {1: '中文', 2: '英语'},
              onChanged: selected.add,
            ),
          ),
        ),
      ),
    );
    final toggle = find.byType(OutlinedButton);
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(find.text('英语').hitTestable(), findsOneWidget);
    await tester.tap(toggle);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 32));
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(find.text('英语').hitTestable(), findsOneWidget);
    await tester.tap(find.text('英语'));
    await tester.pumpAndSettle();
    expect(selected, [2]);
    expect(find.text('英语'), findsNothing);
  });

  testWidgets('selection keeps momentum, fits resized segments and stops on reduced motion', (
    tester,
  ) async {
    Future<void> show(int index, {double width = 400, bool reduced = false, bool rtl = false}) =>
        tester.pumpWidget(
          MediaQuery(
            data: MediaQueryData(disableAnimations: reduced),
            child: Directionality(
              textDirection: rtl ? TextDirection.rtl : TextDirection.ltr,
              child: Align(
                alignment: Alignment.topLeft,
                child: SizedBox(
                  width: width,
                  height: 40,
                  child: MotionSelection(index: index, count: 4, child: const SizedBox.expand()),
                ),
              ),
            ),
          ),
        );
    final indicator = find.byType(DecoratedBox);
    Rect rect() => Rect.fromPoints(tester.getTopLeft(indicator), tester.getBottomRight(indicator));
    await show(0);
    expect(rect().left, 1);
    await show(3);
    await tester.pump(const Duration(milliseconds: 60));
    final before = rect();
    expect(before.left, inExclusiveRange(1, 301));
    expect(before.width, greaterThan(98));
    await show(0);
    expect(rect().left, closeTo(before.left, .001));
    await tester.pump(const Duration(milliseconds: 4));
    expect(rect().left, greaterThan(before.left));
    await show(0, width: 240);
    for (var frame = 0; frame < 24; frame++) {
      await tester.pump(const Duration(milliseconds: 12));
      expect(rect().left, greaterThanOrEqualTo(0));
      expect(rect().right, lessThanOrEqualTo(240));
      expect(rect().width, inInclusiveRange(53, 63));
    }
    await tester.pumpAndSettle();
    expect(rect().left, 1);
    await show(2);
    await tester.pump(const Duration(milliseconds: 50));
    await show(2, reduced: true);
    expect(rect().left, 201);
    await show(2, rtl: true);
    await tester.pump(const Duration(milliseconds: 30));
    expect(rect().left, 101);
    expect(rect().width, 98);
  });

  testWidgets('page reversal preserves position, complementary opacity and active input', (
    tester,
  ) async {
    Future<void> show(String label, int direction, {double width = 300}) => tester.pumpWidget(
      MediaQuery(
        data: const MediaQueryData(),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Align(
            alignment: Alignment.topLeft,
            child: SizedBox(
              width: width,
              height: 150,
              child: PageMotion(
                direction: direction,
                child: Text(label, key: ValueKey(label)),
              ),
            ),
          ),
        ),
      ),
    );
    double opacity(String label) => tester
        .widget<Opacity>(find.ancestor(of: find.text(label), matching: find.byType(Opacity)))
        .opacity;
    double x(String label) => tester.getTopLeft(find.text(label)).dx;
    await show('甲', 1);
    final first = tester.element(find.text('甲'));
    await show('乙', 1);
    expect(x('乙'), inExclusiveRange(0, 16));
    await tester.pump(const Duration(milliseconds: 74));
    // At 40% the text on the departing page should still read as one layer.
    expect(opacity('甲'), greaterThan(.90));
    expect(opacity('乙'), lessThan(.10));
    await tester.pump(const Duration(milliseconds: 18));
    expect(opacity('甲'), inInclusiveRange(.45, .55));
    expect(opacity('乙'), inInclusiveRange(.45, .55));
    final before = x('甲');
    expect(before, lessThan(0));
    await show('甲', -1);
    expect(tester.element(find.text('甲')), same(first));
    expect(x('甲'), closeTo(before, .001));
    expect(find.text('乙').hitTestable(), findsNothing);
    expect(find.text('甲').hitTestable(), findsOneWidget);
    for (var frame = 0; frame < 4; frame++) {
      await tester.pump(const Duration(milliseconds: 12));
      expect(opacity('甲') + opacity('乙'), closeTo(1, .0001));
      expect(x('甲'), greaterThan(before));
    }
    await tester.pumpAndSettle();
    expect(find.text('乙'), findsNothing);
    await show('乙', 1, width: 760);
    expect(x('乙'), inInclusiveRange(20, 28));
    await tester.pump(const Duration(milliseconds: 25));
    final outgoing = opacity('甲');
    await show('丙', 1);
    expect(find.text('乙'), findsNothing);
    expect(opacity('甲'), closeTo(outgoing, .001));
    await tester.pump(const Duration(milliseconds: 48));
    final fading = opacity('甲');
    final position = x('甲');
    expect(fading, inExclusiveRange(.5, 1));
    await show('丁', 1);
    expect(find.text('丙'), findsNothing);
    expect(opacity('甲'), closeTo(fading, .001));
    expect(x('甲'), closeTo(position, .001));
    expect(opacity('甲') + opacity('丁'), closeTo(1, .0001));
    await tester.pumpAndSettle();
    expect(opacity('丁'), 1);
  });

  testWidgets('anchored dialogs cap travel and close from the current frame', (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(2400, 1080);
    addTearDown(tester.view.reset);
    const trigger = ValueKey('trigger');
    const panel = ValueKey('dialog');
    final themes = DesktopThemes();
    Future<void> mount({bool reduced = false}) => tester.pumpWidget(
      DesktopApp(
        title: '弹窗',
        themes: themes,
        mode: ThemeMode.light,
        reduceMotion: reduced,
        home: const Align(
          alignment: Alignment.topRight,
          child: SizedBox(
            key: trigger,
            width: 80,
            height: 40,
            child: ColoredBox(color: Colors.blue),
          ),
        ),
      ),
    );
    Future<void> open() {
      final context = tester.element(find.byKey(trigger));
      showMotionDialog<void>(
        context,
        const Center(child: SizedBox(key: panel, width: 400, height: 200)),
        source: context,
      );
      return tester.pump();
    }

    void close() => Navigator.pop(tester.element(find.byKey(panel)));
    Offset shift() =>
        tester.getCenter(find.byKey(panel)) - tester.view.physicalSize.center(Offset.zero);

    await mount();
    await open();
    expect(shift().distance, inInclusiveRange(20, 28.01));
    expect(shift().dy, lessThan(0));
    await tester.pump(const Duration(milliseconds: 36));
    final mid = shift();
    expect(mid.dx, greaterThan(0));
    close();
    await tester.pump();
    expect((shift() - mid).distance, lessThan(.01));
    await tester.pumpAndSettle();
    expect(find.byKey(panel), findsNothing);
    await open();
    await tester.pump(const Duration(milliseconds: 125));
    expect(shift().dx, inExclusiveRange(-2, 0));
    await tester.pumpAndSettle();
    expect(shift(), Offset.zero);
    tester.view.physicalSize = const Size(900, 620);
    await tester.pump();
    close();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(shift().dx, greaterThan(0));
    expect(shift().dy, lessThan(0));
    await tester.pump(const Duration(milliseconds: 90));
    await tester.pump();
    expect(find.byKey(panel), findsNothing);
    await open();
    await tester.pump(const Duration(milliseconds: 32));
    await mount(reduced: true);
    expect(shift(), Offset.zero);
    await mount();
    expect(shift(), Offset.zero);
    await tester.pumpAndSettle();
    close();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 42));
    await mount(reduced: true);
    await tester.pump();
    expect(find.byKey(panel), findsNothing);
    expect(find.byKey(trigger).hitTestable(), findsOneWidget);
  });

  testWidgets('an optional row reverses in place and cannot be pressed while exiting', (
    tester,
  ) async {
    final key = GlobalKey();
    var taps = 0;
    Future<void> show(bool visible, {bool reduced = false}) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Align(
            alignment: Alignment.topLeft,
            child: MotionSection(
              child: visible
                  ? GestureDetector(
                      key: key,
                      behavior: HitTestBehavior.opaque,
                      onTap: () => taps++,
                      child: const SizedBox(width: 100, height: 60),
                    )
                  : null,
            ),
          ),
        ),
      ),
    );
    double height() => tester.getSize(find.byType(MotionSection)).height;
    await show(false);
    await show(true);
    await tester.pump(const Duration(milliseconds: 95));
    expect(height(), inExclusiveRange(0, 60));
    await show(false);
    await tester.pump(const Duration(milliseconds: 15));
    final mid = height();
    await tester.tapAt(const Offset(10, 2));
    expect(taps, 0);
    await show(true);
    expect(height(), closeTo(mid, .01));
    await tester.pumpAndSettle();
    expect(height(), 60);
    await tester.tap(find.byKey(key));
    expect(taps, 1);
    await show(false);
    await show(false, reduced: true);
    expect(find.byKey(key), findsNothing);
    expect(height(), 0);
  });

  testWidgets('turning motion back on never brings back a departing page', (tester) async {
    Future<void> show(String label, {bool disabled = false}) => tester.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: disabled),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: PageMotion(
            child: Text(label, key: ValueKey(label)),
          ),
        ),
      ),
    );

    await show('第一页');
    await show('第二页');
    await tester.pump(const Duration(milliseconds: 30));
    expect(find.text('第一页'), findsOneWidget);
    await show('第二页', disabled: true);
    expect(find.text('第一页'), findsNothing);
    await show('第二页');
    expect(find.text('第一页'), findsNothing);
    expect(find.text('第二页'), findsOneWidget);
    await tester.pumpAndSettle();
    await show('第三页');
    expect(find.text('第二页'), findsOneWidget);
    await tester.pumpAndSettle();
    expect(find.text('第二页'), findsNothing);
  });

  testWidgets('only a changed live translation is tinted and old rows do not replay on scroll', (
    tester,
  ) async {
    final state = await _state(tester, reduceMotion: false);
    void preview(String first, {bool live = true}) {
      state.setPreview(
        PreviewData(
          file: 'paired.srt',
          paired: true,
          live: live,
          text: List.generate(
            60,
            (i) => '${i + 1}\n00:00:01,000 --> 00:00:02,000\n原文 $i\n${i == 0 ? first : '译文 $i'}',
          ).join('\n\n'),
        ),
      );
    }

    preview('');
    await tester.pumpAndSettle();
    final table = find.descendant(of: find.byType(PageMotion), matching: find.byType(ListView));
    final scroll = tester.widget<ListView>(table).controller!;
    final tint = find.descendant(
      of: table,
      matching: find.byWidgetPredicate(
        (w) =>
            w is DecoratedBox &&
            w.decoration is BoxDecoration &&
            (w.decoration as BoxDecoration).gradient != null,
      ),
    );
    final source = tester.element(find.text('原文 0'));
    expect(tint, findsNothing);
    preview('新译文');
    await tester.pump();
    expect(tint, findsOneWidget);
    expect(tester.element(find.text('原文 0')), same(source));
    final translation = tester.element(find.text('新译文'));
    await tester.pump(const Duration(milliseconds: 400));
    preview('新译文');
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 160));
    expect(tint, findsNothing);
    expect(tester.element(find.text('新译文')), same(translation));
    scroll.jumpTo(900);
    await tester.pumpAndSettle();
    preview('滚动期间更新');
    await tester.pump();
    expect(scroll.offset, 900);
    scroll.jumpTo(0);
    await tester.pump();
    expect(find.text('滚动期间更新'), findsOneWidget);
    expect(tint, findsNothing);
    preview('最后一次更新');
    await tester.pump();
    expect(tint, findsOneWidget);
    preview('已保存内容', live: false);
    await tester.pump();
    expect(tint, findsNothing);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('preview switches keep outgoing scroll separate and live rows in place', (
    tester,
  ) async {
    final state = await _state(tester, reduceMotion: false);
    final tables = find.descendant(of: find.byType(PageMotion), matching: find.byType(ListView));
    List<ScrollController> controllers() =>
        tester.widgetList<ListView>(tables).map((list) => list.controller!).toList();
    PreviewData file(String name) => PreviewData(
      file: name,
      text: List.generate(
        80,
        (i) => '${i + 1}\n00:00:01,000 --> 00:00:02,000\n$name 第 $i 行',
      ).join('\n\n'),
    );

    state.setPreview(file('a.srt'), animate: true);
    await tester.pumpAndSettle();
    final first = controllers().single;
    first.jumpTo(320);
    await tester.pumpAndSettle();
    state.setPreview(file('a.srt'), live: true);
    await tester.pump(const Duration(milliseconds: 120));
    expect(controllers().single, same(first));
    expect(first.offset, 320);
    state.setPreview(file('b.srt'), animate: true);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 75));
    state.setPreview(file('a.srt'), animate: true);
    await tester.pumpAndSettle();
    expect(controllers().single, same(first));
    expect(first.offset, 320);
    state.setPreview(file('b.srt'), animate: true);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 45));
    expect(controllers(), hasLength(2));
    expect(first.offset, 320);
    expect(controllers().last.offset, 0);
    expect(find.text('a.srt').hitTestable(), findsNothing);
    for (final next in [file('c.srt'), PreviewData(), file('a.srt')]) {
      state.setPreview(next, animate: true);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 25));
      expect(controllers().length, lessThanOrEqualTo(2));
      expect(controllers().every((c) => c.positions.length == 1), isTrue);
    }
    await tester.pumpAndSettle();
    expect(controllers().single.offset, 0);
    expect(find.text('a.srt'), findsOneWidget);
    expect(find.text('暂无字幕'), findsNothing);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('rapid drag re-entry keeps one full-size target and sorting sends one order', (
    tester,
  ) async {
    final state = await _state(tester, reduceMotion: false);
    state.queue.append([
      {'path': 'b.mp4', 'name': 'b.mp4'},
      {'path': 'c.mp4', 'name': 'c.mp4'},
    ]);
    await tester.pumpAndSettle();
    final queue = find.byType(DropTarget).first;
    final target = tester.widget<DropTarget>(queue);
    final event = DropEventDetails(
      localPosition: Offset.zero,
      globalPosition: tester.getCenter(queue),
    );
    target.onDragEntered!(event);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 40));
    target.onDragExited!(event);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 20));
    target.onDragEntered!(event);
    await tester.pump();
    final prompt = find.text('松开以添加到队列');
    expect(prompt, findsOneWidget);
    final outline = find.ancestor(
      of: prompt,
      matching: find.byWidgetPredicate(
        (w) =>
            w is DecoratedBox &&
            w.decoration is BoxDecoration &&
            (w.decoration as BoxDecoration).border?.dimensions.horizontal == 4,
      ),
    );
    expect(tester.getTopLeft(outline), tester.getTopLeft(queue));
    expect(tester.getBottomRight(outline), tester.getBottomRight(queue));
    target.onDragExited!(event);
    await tester.pumpAndSettle();
    expect(prompt, findsNothing);
    final handles = find.byIcon(Icons.drag_indicator_rounded);
    final start = tester.getCenter(handles.first);
    final next = tester.getCenter(handles.at(1));
    final drag = await tester.startGesture(start);
    await tester.pump(const Duration(milliseconds: 100));
    await drag.moveBy(const Offset(0, 8));
    await tester.pump();
    // Cross the next row's midpoint before its top exactly meets the proxy.
    await drag.moveTo(Offset.lerp(start, next, .85)!);
    await tester.pumpAndSettle();
    expect(state.calls, isEmpty);
    await drag.up();
    await tester.pumpAndSettle();
    expect(state.calls.single.$1, 'change_queue');
    expect(state.calls.single.$2, [
      'reorder',
      ['b.mp4', r'D:\Videos\demo.mp4', 'c.mp4'],
    ]);
    expect(state.queue.selected.length, 3);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('preview and single selection are separate while idle and running', (tester) async {
    final state = await _state(tester, reduceMotion: true);
    final queue = state.queue;
    queue.append([
      {'path': 'b.mp4', 'name': 'b.mp4'},
      {'path': 'c.mp4', 'name': 'c.mp4'},
    ]);
    await tester.pumpAndSettle();
    await tester.tap(find.text('示例视频.mp4'));
    await tester.pumpAndSettle();
    expect(state.calls.single.$1, 'preview');
    expect(queue.selected.length, 3);
    state.busy = 'pipeline';
    queue.replace([
      {...queue.jobs.first, 'active': true},
      ...queue.jobs.skip(1),
    ]);
    await tester.pumpAndSettle();
    await tester.tap(find.text('示例视频.mp4'));
    await tester.pumpAndSettle();
    expect(queue.selected.length, 3);
    expect(state.calls.length, 1);
    await tester.tap(find.byType(Checkbox).at(1));
    await tester.pumpAndSettle();
    expect(state.calls.last.$2, [
      'unchecked',
      ['b.mp4'],
    ]);
    await tester.tap(find.byIcon(Icons.filter_1_outlined).last);
    await tester.pumpAndSettle();
    expect(queue.selected, {'c.mp4'});
  });

  testWidgets('live fragments are read-only and comparison exports use new files', (tester) async {
    final state = await _state(tester, reduceMotion: true);
    final text = List.generate(
      100,
      (i) => '${i + 1}\n00:00:01,000 --> 00:00:02,000\n原文\n译文$i',
    ).join('\n\n');
    final live = PreviewData.fromEvent({
      'type': 'translation_preview',
      'message': text,
      'total_segments': 101,
    }, state.preview);
    state.setPreview(live);
    await tester.pumpAndSettle();
    expect(find.textContaining('仅实时预览'), findsOneWidget);
    expect(find.text('100 / 101 段'), findsOneWidget);
    for (final label in ['保存字幕', '分页编辑', '字幕质检', '时间偏移']) {
      await tester.tap(find.text(label), warnIfMissed: false);
      await tester.pumpAndSettle();
    }
    expect(state.calls, isEmpty);
    state.setPreview(
      PreviewData.fromEvent({
        'type': 'preview',
        'message': text,
        'total_segments': 100,
        'paired_preview': true,
        'translation_only': true,
      }, live),
    );
    state.targets.addAll(['existing.partial.srt', 'copy.srt']);
    state.conflict = true;
    await tester.pumpAndSettle();
    await tester.tap(find.text('另存双语对照'));
    await tester.pumpAndSettle();
    expect(find.text('要换个文件名吗？'), findsOneWidget);
    expect(state.calls.single.$2, ['existing.partial.srt', text, null, true]);
    state.conflict = false;
    await tester.tap(find.text('确定'));
    await tester.pumpAndSettle();
    expect(state.calls.last.$2, ['copy.srt', text, null, true]);
    expect(state.preview.path, 'copy.srt');
    await tester.tap(find.text('保存字幕'));
    await tester.pumpAndSettle();
    expect(state.calls.last.$2, ['copy.srt', text, 'v2']);
    expect(state.preview.dirty, isFalse);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('two-page edits survive close, conflict, switching and start cancellation', (
    tester,
  ) async {
    final state = await _state(tester, reduceMotion: true);
    final text = List.generate(
      101,
      (i) => '${i + 1}\n00:00:01,000 --> 00:00:02,000\n原文$i',
    ).join('\n\n');
    state.setPreview(PreviewData(text: text, path: 'draft.srt', revision: 'v1'));
    await tester.pumpAndSettle();
    Future<void> tap(String label) async {
      await tester.tap(find.text(label).last);
      await tester.pumpAndSettle();
    }

    await tap('分页编辑');
    final editor = find.byWidgetPredicate((w) => w is TextField && w.expands);
    final first = tester.widget<TextField>(editor).controller!.text;
    await tester.enterText(editor, first.replaceFirst('原文0', '第一页改动'));
    await tap('下一页');
    final controller = tester.widget<TextField>(editor).controller!;
    await tester.enterText(editor, controller.text.replaceFirst('原文100', '第二页改动'));
    controller.selection = const TextSelection.collapsed(offset: 3);
    await tester.tap(find.byIcon(Icons.close).last);
    await tester.pumpAndSettle();
    expect(find.text('关闭前保存编辑器修改吗？'), findsOneWidget);
    state.conflict = true;
    await tap('保存字幕');
    await tap('取消');
    expect(controller.selection.extentOffset, 3);
    expect(controller.text, contains('第二页改动'));
    await tap('应用到预览');
    expect(state.preview.dirty, isTrue);
    expect(state.preview.text, contains('第一页改动'));
    expect(state.preview.text, contains('第二页改动'));
    await tap('示例视频.mp4');
    expect(find.text('切换文件前保存预览修改吗？'), findsOneWidget);
    await tap('取消');
    await tap('开始处理');
    expect(find.text('开始处理前保存预览修改吗？'), findsOneWidget);
    await tap('取消');
    expect(state.calls.map((call) => call.$1), ['analyze', 'save_preview']);
    final quit = state.quit();
    await tester.pumpAndSettle();
    await tap('取消');
    await quit;
    expect(state.closing, isFalse);
    expect(state.preview.dirty, isTrue);
    state.conflict = false;
    await tap('重试');
    await tap('保存字幕');
    expect(state.preview.dirty, isFalse);
    expect(state.calls.last.$1, 'start_processing');
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  test('queue appends preserve unchecked rows and ignore repeated paths', () {
    final queue = DesktopState().queue;
    queue.replace([
      {'path': 'first', 'active': true},
    ]);
    queue.setSelected('first', false);
    final before = queue.jobs;
    var updates = 0;
    queue.addListener(() => updates++);
    queue.append([
      {'path': 'first', 'active': false},
      {'path': 'ignored', 'ignored': true},
      {'path': 'added'},
    ]);
    queue.append([
      {'path': 'added'},
    ]);
    expect(updates, 1);
    expect(before.length, 1);
    expect(queue.jobs.first['active'], isTrue);
    expect(queue.unchecked, ['first', 'ignored']);
    expect(queue.selected, {'added'});
    expect(queue.canChangeSelection, isTrue);
    queue.removeCompleted('first');
    expect(queue.paths, {'ignored', 'added'});
    queue.setSelected('added', false);
    expect(queue.hasJobs.value, isFalse);
    expect(queue.canChangeSelection, isFalse);
  });

  test('completion bursts preserve selection, order and previously rendered rows', () {
    final queue = DesktopState().queue;
    final items = [
      for (var i = 0; i < 4000; i++) {'path': 'file$i', 'active': i < 3900, 'ignored': i == 3999},
    ];
    queue.replace(items);
    queue.setSelected('file500', false);
    final previousJobs = queue.jobs;
    final previousPaths = queue.paths;
    for (var i = 0; i < 500; i++) {
      queue.removeCompleted('file$i');
    }
    queue.removeCompleted('file0');
    queue.removeCompleted('file3900');
    expect(queue.jobs, items.skip(500));
    expect(queue.paths.length, 3500);
    expect(previousJobs.length, 4000);
    expect(previousPaths.length, 4000);
    expect(queue.unchecked, ['file500', 'file3999']);
    expect(queue.canChangeSelection, isTrue);
    queue.replace([
      ...queue.jobs,
      {'path': 'file0', 'active': false},
    ]);
    queue.removeCompleted('file0');
    expect(queue.jobs.last['path'], 'file0');
    expect(queue.selected, contains('file0'));
    queue.selectOnly('file3999');
    expect(queue.hasJobs.value, isFalse);
    expect(queue.canChangeSelection, isTrue);
    queue.setSelected('file501', true);
    expect(queue.hasJobs.value, isTrue);
    queue.removeCompleted('file501');
    expect(queue.hasJobs.value, isFalse);
    queue.toggleAll();
    expect(queue.hasJobs.value, isTrue);
    expect(queue.unchecked, isEmpty);
    queue.toggleAll();
    expect(queue.canChangeSelection, isFalse);
    expect(queue.hasJobs.value, isFalse);
  });

  testWidgets('queue status follows the current file at large desktop text sizes', (tester) async {
    final state = await _state(
      tester,
      reduceMotion: false,
      size: const Size(1024, 680),
      textScale: 1.5,
    );
    final queue = state.queue;
    final active = [
      for (var i = 0; i < 3; i++)
        {'path': 'media$i', 'name': '文件名很长的第${i + 1}段示例视频.mp4', 'active': true},
    ];
    queue.replace(active);
    queue.updateActivity('file_started', 'media0');
    await tester.pumpAndSettle();
    expect(find.text('处理中'), findsOneWidget);
    expect(find.text('等待处理'), findsWidgets);
    queue.updateActivity('file_failed', 'media0');
    queue.updateActivity('file_started', 'media1');
    await tester.pump();
    expect(find.text('处理失败'), findsOneWidget);
    expect(find.text('处理中'), findsOneWidget);
    expect(queue.activity('media1', 'paused'), '已暂停');
    expect(queue.activity('media0', 'paused'), '处理失败');
    queue.removeCompleted('media1');
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 45));
    queue.replace([
      active.first,
      active.last,
      {...active[1], 'active': false},
    ]);
    queue.updateActivity('file_started', 'media1');
    await tester.pumpAndSettle();
    expect(find.text('处理中'), findsNothing);
    expect(queue.jobs.length, 3);
    expect(queue.selected, contains('media1'));
    expect(queue.canChangeSelection, isTrue);
    queue.replace([]);
    await tester.pumpAndSettle();
    expect(find.text('拖入视频、音频或文件夹'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('CJK labels in Forui, Material and chips keep the Chinese stack', (tester) async {
    await _state(tester, reduceMotion: true);

    // Forui FButton (previously Forui's bundled Inter with a per-glyph fallback).
    for (final label in ['更多设置', '浏览', '默认目录', '开始处理', '保存字幕']) {
      expect(_font(tester, label), 'Microsoft YaHei UI', reason: label);
    }
    // Material FilterChip with an explicit labelStyle.
    expect(_font(tester, 'AI 翻译'), 'Microsoft YaHei UI');
    // Panel header and preview content inherit the Material text theme.
    expect(_font(tester, '待处理文件'), 'Microsoft YaHei UI');
    final preview = tester
        .widgetList<SelectableText>(find.byType(SelectableText))
        .firstWhere((widget) => (widget.data ?? '').contains('今天想和你聊聊'));
    expect(preview.style?.fontFamily, 'Microsoft YaHei UI');

    final fallback = DefaultTextStyle.of(tester.element(find.text('更多设置')))
        .style
        .fontFamilyFallback;
    expect(fallback, contains('Microsoft YaHei'));
    expect(fallback, isNot(contains('packages/forui/Inter')));

    // With Windows animations disabled, counts render statically.
    expect(find.byType(AnimatedFlipCounter), findsNothing);

    // Unmount so the GPU monitor timer/future cannot outlive the test.
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('counts use the animated counter only while motion is enabled', (tester) async {
    await _state(tester, reduceMotion: false);
    expect(find.byType(AnimatedFlipCounter), findsWidgets);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });
}
