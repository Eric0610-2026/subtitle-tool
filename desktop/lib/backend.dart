import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:path/path.dart' as p;

typedef Json = Map<String, dynamic>;

Json object(dynamic value) => value is Map ? Map<String, dynamic>.from(value) : {};

List<dynamic> array(dynamic value) => value is List ? value : const [];

const _largeMessage = 64 * 1024;

// asyncMap keeps the wire order, even when a full SRT is followed by a short event.
FutureOr<Json> _decodeLine(String line) {
  Json decode() {
    try {
      return object(jsonDecode(line));
    } on FormatException {
      return {};
    }
  }

  return line.length >= _largeMessage ? Isolate.run(decode) : decode();
}

Future<String> _encodeLarge(Json request) => Isolate.run(() => jsonEncode(request));

// Language corrections nest the selected paths inside a map. Checking just the
// top-level arguments misses the largest request when all media are selected.
bool _largeArgument(dynamic value) => switch (value) {
  String text => text.length >= _largeMessage,
  List items => items.length >= 512 || items.any(_largeArgument),
  Map fields => fields.length >= 512 || fields.values.any(_largeArgument),
  _ => false,
};

class Backend {
  Backend(this.root);

  final String root;
  final events = StreamController<Json>.broadcast();
  final _pending = <int, Completer<dynamic>>{};
  Process? _process;
  ServerSocket? _server;
  int _nextId = 0;
  Future<void> _writes = Future.value();
  bool _closing = false;
  String _stderr = '';

  static String findRoot() {
    final supplied = Platform.environment['SUBTITLE_TOOL_ROOT'];
    for (final start in [
      if (supplied != null) supplied,
      Directory.current.path,
      p.dirname(Platform.resolvedExecutable),
    ]) {
      var dir = Directory(p.absolute(start));
      while (true) {
        if (File(p.join(dir.path, 'subtitle_app', 'desktop_backend.py')).existsSync()) {
          return dir.path;
        }
        if (dir.parent.path == dir.path) break;
        dir = dir.parent;
      }
    }
    throw StateError('找不到字幕工具项目目录。请在项目目录内启动。');
  }

  Future<Json> start() async {
    final venv = p.join(root, '.venv', 'Scripts', 'python.exe');
    final process = await Process.start(
      File(venv).existsSync() ? venv : 'python.exe',
      ['-u', '-m', 'subtitle_app.desktop_backend'],
      workingDirectory: root,
      environment: {'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
    );
    _process = process;
    const utf8Lines = Utf8Decoder(allowMalformed: true);
    final stdout = process.stdout
        .transform(utf8Lines)
        .transform(const LineSplitter())
        .asyncMap(_decodeLine)
        .listen(_receive);
    final stderr = process.stderr.transform(utf8Lines).listen((value) {
      _stderr += value;
      if (_stderr.length > 6000) _stderr = _stderr.substring(_stderr.length - 6000);
    });
    var exitCode = 0;
    unawaited(
      Future.wait<void>([
        process.exitCode.then((code) => exitCode = code),
        stdout.asFuture<void>(),
        stderr.asFuture<void>(),
      ]).then((_) {
        _process = null;
        final detail = _stderr.trim().isEmpty ? '退出代码 $exitCode' : _stderr.trim();
        for (final pending in _pending.values) {
          pending.completeError(StateError(detail));
        }
        _pending.clear();
        if (!_closing) events.add({'type': 'backend_closed', 'message': detail});
      }),
    );
    return object(await call('initial_state').timeout(const Duration(seconds: 30)));
  }

  void _receive(Json message) {
    if (message['event'] is Map) {
      events.add(object(message['event']));
      return;
    }
    final pending = _pending.remove(message['id']);
    if (pending == null) return;
    if (message.containsKey('error')) {
      pending.completeError(Exception(message['error']));
    } else {
      pending.complete(message['result']);
    }
  }

  Future<dynamic> call(String command, [List<dynamic> args = const []]) async {
    final process = _process;
    if (process == null || _closing) throw StateError('字幕处理后端已退出');
    final id = ++_nextId;
    final request = {
      'id': id,
      'command': command,
      'args': args,
      if (command == 'initial_state') ...{'queueDeltas': true, 'queueAppends': true},
    };
    final reply = _pending[id] = Completer<dynamic>();
    // Keep request order when a large save is still being encoded.
    _writes = _writes.then((_) async {
      try {
        if (process != _process) throw StateError('字幕处理后端已退出');
        final large = args.any(_largeArgument);
        process.stdin.writeln(large ? await _encodeLarge(request) : jsonEncode(request));
      } catch (error, stack) {
        _pending.remove(id)?.completeError(error, stack);
      }
    });
    return reply.future;
  }

  Future<void> listenForHandoffs(int port, Future<void> Function() showWindow) async {
    _server = await ServerSocket.bind(InternetAddress.loopbackIPv4, port);
    _server!.listen((socket) async {
      final bytes = <int>[];
      Json result;
      try {
        final line = await socket
            .timeout(const Duration(seconds: 5))
            .map((chunk) {
              if (bytes.length + chunk.length > 65536) throw const FormatException('请求过大');
              bytes.addAll(chunk);
              return bytes.indexOf(10);
            })
            .firstWhere((end) => end >= 0);
        result = object(await call('handoff', [utf8.decode(bytes.sublist(0, line))]));
        if (result['ok'] == true) await showWindow();
      } catch (error) {
        result = {'ok': false, 'error': error.toString()};
      }
      try {
        socket.writeln(jsonEncode(result));
        await socket.flush();
      } on SocketException {
        // The sender may already have disconnected.
      } finally {
        socket.destroy();
      }
    });
  }

  Future<void> close() async {
    if (_closing) return;
    _closing = true;
    await _server?.close();
    final process = _process;
    if (process == null) return;
    try {
      await _writes;
      process.stdin.writeln(jsonEncode({'command': 'shutdown'}));
      await process.stdin.close();
      await process.exitCode;
    } on Exception {
      process.kill();
    }
  }
}
