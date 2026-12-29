import 'package:animated_flip_counter/animated_flip_counter.dart';
import 'package:desktop_ui/desktop_ui.dart' show PageMotion;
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
