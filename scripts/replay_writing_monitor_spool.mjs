import {replayWritingEvents} from 'file:///E:/AI/codex/writing-site/src/writing-monitor.mjs';

try {
 const runId = process.argv[2];
 const acknowledged = await replayWritingEvents(runId);
 console.log(JSON.stringify({run_id:runId, acknowledged}));
} catch {
 console.error('Writing monitor replay failed. Check the run ID, spool, token, and receiver.');
 process.exitCode = 1;
}
