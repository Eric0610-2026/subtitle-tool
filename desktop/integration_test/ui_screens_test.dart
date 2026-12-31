import 'dart:io';
import 'dart:ui' as ui;

import 'package:desktop_drop/desktop_drop.dart';
import 'package:flutter/foundation.dart' show kProfileMode;
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/rendering.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:subtitle_tool/backend.dart';
import 'package:subtitle_tool/main.dart';

const _sample = '''
1
00:00:01,200 --> 00:00:04,360
今天想和你聊聊，为什么有些工具用起来特别顺手。
Today I want to talk about why some tools feel effortless to use.

2
00:00:04,500 --> 00:00:08,100
不是因为按钮更多，而是每一次操作都有清楚的反馈。
It is not about having more buttons, but clear feedback for every action.

3
00:00:08,280 --> 00:00:11,600
我们把重复的步骤收起来，把重要的状态放到眼前。
We tuck repetitive steps away and keep important states in view.
''';

class _FakeBackend extends Backend {
  _FakeBackend() : super('');
  final starts = <List<dynamic>>[];
  final saves = <List<dynamic>>[];

  @override
  Future<dynamic> call(String command, [List<dynamic> args = const []]) async {
    switch (command) {
      case 'save_preview':
        saves.add(args);
        if (saves.length == 1) return {'conflict': true};
        return {'revision': 'saved-${saves.length}'};
      case 'start_processing':
        starts.add(args);
        return null;
      case 'history':
        return {
          'done': [
            for (var i = 1; i <= 57; i++)
              r'D:\Videos\已完成\'
                  '第${i.toString().padLeft(2, '0')}集_示例视频文件名.mp4',
          ],
          'ignored': const <String>[],
        };
      case 'cache':
        return [
          for (var i = 1; i <= 57; i++)
            [
              '示例原文句子 $i：这是用于检查翻译缓存分页的较长文本。',
              'Example source sentence $i used to check cache pagination.',
            ],
        ];
      case 'model_states':
        return {
          'whisper': {'loaded': true, 'name': 'faster-whisper-large-v3-turbo'},
          'hy-mt3': {'loaded': true, 'owned': true, 'running': true},
        };
      case 'analyze':
        return {
          'blocks': _sample.trim().split('\n\n'),
          'text': _sample.trim(),
          'issues': <dynamic>[],
        };
      default:
        return {};
    }
  }
}

void main() {
  final binding = IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  final output = Platform.environment['SUBTITLE_UI_SHOTS'];

  testWidgets('dashboard and dialogs render with the Windows font stack', (tester) async {
    final state = DesktopState()
      ..initial = {
        'languages': const {'zh': '中文', 'ja': '日语', 'en': '英语'},
        'media': const ['.mp4', '.mkv', '.mov', '.mp3', '.wav'],
        'videos': const ['.mp4', '.mkv', '.mov'],
        'analyzeFields': true,
      }
      ..ready = true
      ..status = '就绪'
      ..overall = 46
      ..overallDetail = '正在转写第 2 个文件 · 预计剩余 03:12'
      ..stage = '语音识别'
      ..stagePercent = 72
      ..stageDetail = '03:15 / 12:40 · whisper-large-v3-turbo'
      ..counter = '已转写 1 · 已翻译 0 · 缓存 0'
      ..directory.text = r'D:\Videos\待处理';
    state.hardware.value = {
      'devices': [
        {'name': 'NVIDIA GPU', 'load': '72', 'used': '4210', 'total': '6144', 'watts': 72.5},
      ],
      'cpu': 24.0,
      'source': 'CPU + GPU',
      'watts': 96.5,
    };
    state.results = {
      'kind': 'pipeline',
      'started': '2026-12-27 10:00:00',
      'energy': {
        'wh': 24.6,
        'by_source': {'CPU + GPU': 24.6},
        'partial': false,
      },
      'rows': [
        {'path': r'D:\Videos\示例视频.mp4', 'status': '成功', 'elapsed': '00:15:20'},
      ],
    };
    state.queue.replace([
      {
        'path': r'D:\Videos\待处理\晨间访谈.mp4',
        'name': '晨间访谈.mp4',
        'size': '248.6 MB',
        'audio': false,
        'ignored': false,
        'active': false,
      },
      {
        'path': r'D:\Videos\待处理\产品演示.mkv',
        'name': '产品演示.mkv',
        'size': '512.4 MB',
        'audio': false,
        'ignored': false,
        'active': false,
      },
      {
        'path': r'D:\Videos\待处理\播客录音.mp3',
        'name': '播客录音.mp3',
        'size': '36.2 MB',
        'audio': true,
        'ignored': false,
        'active': false,
      },
    ]);
    state.setPreview(
      PreviewData(
        text: _sample.trim(),
        path: r'D:\Videos\待处理\晨间访谈.srt',
        revision: 'opened',
        file: r'D:\Videos\待处理\晨间访谈.srt',
        paired: true,
      ),
    );
    state.log('应用就绪');
    state.log('已恢复 3 个队列文件，等待手动开始');
    state.log('本地翻译服务默认端口被占用，将尝试自动恢复', 'WARNING');
    final backend = _FakeBackend();
    state.backend = backend;

    final boundary = GlobalKey();
    Future<void> mount() => tester.pumpWidget(
      RepaintBoundary(
        key: boundary,
        child: SubtitleApp(state: state),
      ),
    );
    await mount();
    await tester.pump(const Duration(milliseconds: 1200));
    await tester.pumpAndSettle();

    Future<void> capture(String name) async {
      if (output == null) return;
      final render = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary));
      final image = await render.toImage(pixelRatio: 1);
      final data = await image.toByteData(format: ui.ImageByteFormat.png);
      image.dispose();
      final file = File('$output/$name.png');
      await file.parent.create(recursive: true);
      await file.writeAsBytes(data!.buffer.asUint8List());
    }

    expect(find.text('待处理文件'), findsOneWidget);
    expect(find.text('字幕预览'), findsOneWidget);
    expect(find.byIcon(Icons.bolt_rounded), findsOneWidget);
    expect(find.text('96.5 W'), findsOneWidget);
    expect(find.textContaining('CPU + GPU'), findsNothing);
    await capture('main-dark');
    if (output != null) {
      final queue = find.byType(DropTarget).first;
      final target = tester.widget<DropTarget>(queue);
      final event = DropEventDetails(
        localPosition: tester.getSize(queue).center(Offset.zero),
        globalPosition: tester.getCenter(queue),
      );
      target.onDragEntered!(event);
      await tester.pumpAndSettle();
      await capture('drop-queue');
      target.onDragExited!(event);
      await tester.pumpAndSettle();
      final drag = await tester.startGesture(
        tester.getCenter(find.byIcon(Icons.drag_indicator_rounded).first),
      );
      await tester.pump(const Duration(milliseconds: 100));
      await drag.moveBy(const Offset(0, 8));
      await tester.pump();
      await drag.moveBy(const Offset(0, 35));
      await tester.pumpAndSettle();
      await capture('queue-lift');
      await drag.cancel();
      await tester.pumpAndSettle();
    }
    await tester.tap(find.text('处理结果'));
    await tester.pumpAndSettle();
    expect(find.textContaining('24.60 Wh（0.02460 度）'), findsOneWidget);
    await capture('energy-results');
    Navigator.of(tester.element(find.text('最近一轮处理结果'))).pop();
    await tester.pumpAndSettle();

    await tester.tap(find.text('纠正语言'));
    await tester.pumpAndSettle();
    expect(find.textContaining('勾选的 3 个文件'), findsOneWidget);
    await tester.tap(find.text('从头转写'));
    await tester.pumpAndSettle();
    expect(backend.starts, isEmpty);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(backend.starts, isEmpty);
    final first = state.queue.jobs.first['path'] as String;
    state.queue.setSelected(first, false);
    await tester.pumpAndSettle();
    await tester.tap(find.text('纠正语言'));
    await tester.pumpAndSettle();
    expect(find.textContaining('勾选的 2 个文件'), findsOneWidget);
    await tester.tap(find.text('请选择'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('日语'));
    await tester.pumpAndSettle();
    await capture('correct-language');
    await tester.tap(find.text('从头转写'));
    await tester.pumpAndSettle();
    expect(backend.starts.single, [
      true,
      false,
      [first],
      {'language': 'ja', 'paths': state.queue.jobs.skip(1).map((job) => job['path']).toList()},
    ]);
    state.queue.setSelected(first, true);
    await tester.pumpAndSettle();

    await tester.tap(find.text('更多设置'));
    if (output != null) {
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      await capture('settings-enter');
    }
    await tester.pump(const Duration(milliseconds: 600));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('永久保存'), findsOneWidget);
    await capture('settings-dark');

    await tester.tap(find.text('外观'));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('主题色'), findsOneWidget);
    await capture('appearance-dark');
    Navigator.of(tester.element(find.text('主题色'))).pop();
    await tester.pump(const Duration(milliseconds: 500));

    await tester.tap(find.text('处理历史'));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('处理历史 · 57 条'), findsOneWidget);
    await capture('records-dark');
    await tester.tap(find.text('下一页'));
    if (output != null) {
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 70));
      await capture('records-turn');
    }
    await tester.pump(const Duration(milliseconds: 600));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('第 2 / 2 页'), findsOneWidget);
    await capture('records-page2-dark');
    await tester.tap(find.text('已忽略'));
    await tester.pump();
    if (output != null) {
      await tester.pump(const Duration(milliseconds: 60));
      await capture('records-select');
    }
    await tester.pumpAndSettle();
    expect(find.text('暂无记录'), findsOneWidget);
    await tester.tap(find.text('已完成'));
    await tester.pumpAndSettle();
    expect(find.text('第 1 / 2 页'), findsOneWidget);
    Navigator.of(tester.element(find.text('处理历史 · 57 条'))).pop();
    await tester.pump(const Duration(milliseconds: 500));

    Navigator.of(tester.element(find.text('永久保存'))).pop();
    await tester.pump(const Duration(milliseconds: 400));
    state.previewAppearance((mode: ThemeMode.light, accent: null));
    await tester.pumpAndSettle();
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    await capture('main-light');
    if (kProfileMode) {
      binding.framePolicy = LiveTestWidgetsFlutterBindingFramePolicy.fullyLive;
      final source = state.preview;
      await binding.watchPerformance(() async {
        for (var i = 0; i < 2; i++) {
          state.setPreview(PreviewData(text: _sample, file: 'example.srt'), animate: true);
          await tester.pumpAndSettle();
          state.setPreview(source, animate: true);
          await tester.pumpAndSettle();
          for (final label in ['更多设置', '处理历史', '下一页', '上一页', '已忽略', '已完成']) {
            await tester.tap(find.text(label).hitTestable().first);
            await tester.pumpAndSettle();
          }
          for (final title in ['处理历史 · 57 条', '永久保存']) {
            Navigator.of(tester.element(find.text(title))).pop();
            await tester.pumpAndSettle();
          }
        }
      }, reportKey: 'preview_and_history');
    }
    final progress = tester.element(find.text('总进度'));
    expect((progress.widget as Text).style?.color, Theme.of(progress).colorScheme.onSurface);

    await tester.tap(find.text('分页编辑'));
    await tester.pump(const Duration(milliseconds: 700));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('保存字幕'), findsWidgets);
    await capture('editor-light');
    await tester.tap(find.text('保存字幕').last);
    await tester.pumpAndSettle();
    expect(find.text('要另存一份字幕吗？'), findsOneWidget);
    await capture('save-conflict-light');
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(find.text('应用到预览'), findsOneWidget);
    expect(backend.saves.single.last, 'opened');
    await tester.tap(find.text('应用到预览'));
    await tester.pumpAndSettle();
    expect(state.preview.revision, 'opened');
    for (final expected in ['opened', 'saved-2']) {
      await tester.tap(find.text('保存字幕'));
      await tester.pumpAndSettle();
      expect(backend.saves.last.last, expected);
    }
    expect(state.preview.revision, 'saved-3');
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();

    final saved = state.preview;
    state.setPreview(
      PreviewData.fromEvent({
        'type': 'translation_preview',
        'file': saved.file,
        'message': saved.text,
        'total_segments': 201,
      }, saved),
    );
    await tester.pumpAndSettle();
    expect(find.textContaining('仅实时预览'), findsOneWidget);
    await tester.tap(find.text('保存字幕'), warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(backend.saves.length, 3);
    await capture('readonly-preview-light');
    state.setPreview(
      PreviewData.fromEvent({
        'type': 'preview',
        'partial': true,
        'message': saved.text,
        'source_path': r'D:\Videos\待处理\晨间访谈.translated.partial.srt',
        'revision': 'partial',
      }, state.preview),
    );
    await tester.pumpAndSettle();
    expect(find.textContaining('部分稿'), findsOneWidget);
    await tester.tap(find.text('保存字幕'));
    await tester.pumpAndSettle();
    expect(backend.saves.last, [state.preview.path, saved.text, 'partial']);
    state.setPreview(saved);
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();

    await tester.tap(find.text('本地模型管理'));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('Whisper'), findsOneWidget);
    expect(find.text('Hy-MT3'), findsOneWidget);
    await capture('models-light');
    Navigator.of(tester.element(find.text('刷新状态'))).pop();
    await tester.pump(const Duration(milliseconds: 500));

    state.busy = 'pipeline';
    state.status = '处理中';
    state.queue.replace([
      for (final job in state.queue.jobs) {...job, 'active': true},
    ]);
    state.queue.updateActivity('file_started', first);
    state.queue.updateActivity('file_failed', first);
    final second = state.queue.jobs[1]['path'] as String;
    state.queue.updateActivity('file_started', second);
    await mount();
    await tester.pumpAndSettle();
    expect(find.text('处理失败'), findsOneWidget);
    expect(find.text('等待处理'), findsOneWidget);
    expect(find.text('处理中'), findsNWidgets(2));
    await capture('running-light');

    Future<void> liveProgress() async {
      final lines = _sample.trim().split('\n\n');
      void translate(int count) {
        state.setPreview(
          PreviewData.fromEvent({
            'type': 'translation_preview',
            'file': saved.file,
            'message': [
              for (final (i, line) in lines.indexed)
                i < count ? line : line.substring(0, line.lastIndexOf('\n')),
            ].join('\n\n'),
          }, state.preview),
        );
      }

      state.stage = '字幕翻译';
      state.stagePercent = 0;
      state.stageDetail = '本地翻译';
      state.overallDetail = '正在翻译第 2 个文件';
      state.counter = '已转写 3 · 已翻译 0 · 缓存 0';
      state.progressUpdates.refresh();
      translate(0);
      await tester.pumpAndSettle();
      for (var i = 1; i <= 12; i++) {
        if (i % 4 == 0) translate(i ~/ 4);
        state.overall = 46 + i * 2;
        state.stagePercent = (i * 100 / 12).round();
        state.counter = '已转写 3 · 已翻译 ${i ~/ 4} · 缓存 0';
        state.progressUpdates.refresh();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 60));
        if (i == 5) await capture('live-translation');
      }
      await tester.pumpAndSettle();
      expect(find.text('70%'), findsOneWidget);
      expect(find.text('100%'), findsOneWidget);
      expect(
        find.text('We tuck repetitive steps away and keep important states in view.'),
        findsOneWidget,
      );
      expect(backend.saves, hasLength(4));
    }

    if (kProfileMode) {
      await binding.watchPerformance(liveProgress, reportKey: 'live_translation');
    } else {
      await liveProgress();
    }
    state.queue.removeCompleted(second);
    await tester.pumpAndSettle();
    expect(find.text('产品演示.mkv'), findsNothing);
    state.busy = null;
    state.status = '就绪';
    state.stage = '当前阶段';
    state.overall = state.stagePercent = 0;
    state.overallDetail = '等待开始';
    state.stageDetail = '';
    state.counter = '已转写 0 · 已翻译 0 · 缓存 0';
    state.queue.replace(const []);
    state.setPreview(PreviewData());
    await mount();
    await tester.pump(const Duration(milliseconds: 800));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.text('拖入视频、音频或文件夹'), findsOneWidget);
    expect(find.text('暂无字幕'), findsOneWidget);
    await capture('empty-light');
  });
}
