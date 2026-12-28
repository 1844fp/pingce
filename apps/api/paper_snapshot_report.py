"""Plain text export of a stored writing snapshot, including observation coverage."""


def render_snapshot(resource):
    body = resource['body']
    summary = body['summary']

    def label(value):
        return ' '.join(str(value).split())

    def measured(value):
        return '缺测' if value is None else str(value)

    lines = [
        '论文写作任务快照', '',
        f"任务 {label(summary['run_id'])}　版本 {label(summary['version'])}　证据 {label(summary['evidence_mode'])}",
        f"统计截止 {label(summary['as_of'])}　快照 {resource['id']}　冻结清单 {body['manifest_id']}",
    ]
    for row in summary['stages']:
        lines.extend(['', f"{label(row['stage'])} / {label(row['agent'])}",
                      f"计划 {row['planned']} 项，到期 {row['due']} 项，按时通过 {row['on_time']} 项，到期无回执 {row['due_without_receipt']} 项。"])
        states = '、'.join(f"{label(name)} {count}" for name,count in sorted(row['task_statuses'].items()))
        lines.append('任务状态　' + states)
        model = row['model_usage']
        count = model['observed_attempts']
        for name, field in [('输入', 'input_tokens'), ('输出','output_tokens')]:
            item = model[field]
            lines.append(f"{name} Token 已知小计 {measured(item['known_sum'])}，有计量回执 {item['known_count']}/{count}。")
        def timing(stats):
            if stats is None:
                return '旧快照未统计耗时。'
            return f"单次 P95 {measured(stats['p95_ms'])} 毫秒，有耗时记录 {stats['observed']}/{stats['observed']+stats['missing']}。"
        lines.append('模型调用　' + timing(model.get('latency')))
        if 'task_latency' in row:
            t = row['task_latency']
            lines.append(f"受理至保存或停止 P95 {measured(t['p95_ms'])} 毫秒，有首尾回执 {t['observed']}/{row['planned']}。")
        for tool, stats in sorted(row['tools'].items()):
            lines.append(f"工具 {label(tool)} 尝试 {stats['attempts']} 次。")
            for key, name in [('returned','正常返回'),('success','执行成功'),('correct','结果正确')]:
                metric = stats.get(key)
                if metric:
                    lines.append(f"  {name} {metric['passed']} 次，已判定 {metric['observed']} 次，缺测 {metric['missing']} 次。")
            lines.append('  ' + timing(stats.get('latency')))
    return '\n'.join(lines) + '\n'
