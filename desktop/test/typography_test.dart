import 'package:animated_flip_counter/animated_flip_counter.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:subtitle_tool/main.dart';

const _sample = '''
1
00:00:01,200 --> 00:00:04,360
今天想和你聊聊，为什么有些工具用起来特别顺手。
Today I want to talk about why some tools feel effortless to use.
''';

Future<DesktopState> _state(
  WidgetTester tester, {
  required bool reduceMotion,
  Size size = const Size(1280, 880),
  double textScale = 1,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  final state = DesktopState()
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
