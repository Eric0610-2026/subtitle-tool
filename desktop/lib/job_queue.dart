part of 'main.dart';

/// Backend snapshots own the order and active flags. Selection stays local.
class _JobQueue extends ChangeNotifier {
  final hasJobs = ValueNotifier(false);
  final jobs = <Json>[];
  Set<String> paths = {};
  final selected = <String>{};
  final _inactive = <String>{};
  int _selectedInactive = 0;

  bool get hasInactive => _inactive.isNotEmpty;
  bool get canChangeSelection => _selectedInactive > 0;

  void replace(dynamic items) {
    jobs.clear();
    paths = {};
    _inactive.clear();
    _selectedInactive = 0;
    var runnable = false;
    for (final item in array(items)) {
      final job = item is Json ? item : object(item);
      final path = job['path'] as String;
      jobs.add(job);
      paths.add(path);
      if (job['ignored'] != true) runnable = true;
      if (job['active'] != true) {
        _inactive.add(path);
        if (selected.contains(path)) _selectedInactive++;
      }
    }
    selected.retainAll(paths);
    hasJobs.value = runnable;
    notifyListeners();
  }

  void setSelected(String path, bool value) {
    if (!paths.contains(path)) return;
    final changed = value ? selected.add(path) : selected.remove(path);
    if (!changed) return;
    if (_inactive.contains(path)) _selectedInactive += value ? 1 : -1;
    notifyListeners();
  }

  void selectOnly(String path) {
    if (!paths.contains(path)) return;
    selected
      ..clear()
      ..add(path);
    _selectedInactive = _inactive.contains(path) ? 1 : 0;
    notifyListeners();
  }

  void toggleAll() {
    if (selected.length == jobs.length) {
      selected.clear();
      _selectedInactive = 0;
    } else {
      selected.addAll(paths);
      _selectedInactive = _inactive.length;
    }
    notifyListeners();
  }
}
