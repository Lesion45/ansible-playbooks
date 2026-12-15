"""Keep the normal Ansible output and save actual recap counters for the launcher."""
import json
import os
from pathlib import Path
from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'aggregate'
    CALLBACK_NAME = 'pz4_report'
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super().__init__()
        self.data = {}
        self.changed_tasks = []

    def record_change(self, result):
        if result._result.get('changed'):
            # Names only: never copy module arguments, return values or secrets.
            name = '<no_log task>' if result._task.no_log else result._task.get_name()
            item = {'host': result._host.get_name(), 'task': name}
            if item not in self.changed_tasks:
                self.changed_tasks.append(item)

    def v2_runner_item_on_ok(self, result):
        self.record_change(result)

    def v2_runner_on_ok(self, result):
        self.record_change(result)
        data = result._result.get('ansible_stats', {}).get('data', {})
        # Deliberately collect only explicitly public report fields, never hostvars.
        for key in ('pz4_busy_containers', 'pz4_images', 'pz4_url'):
            if key in data:
                self.data[key] = data[key]

    def v2_playbook_on_stats(self, stats):
        filename = os.environ.get('PZ4_STATS_FILE')
        if filename:
            path = Path(filename)
            value = {'hosts': {host: stats.summarize(host) for host in stats.processed},
                     'data': self.data, 'changed_tasks': self.changed_tasks}
            path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            path.chmod(0o600)
