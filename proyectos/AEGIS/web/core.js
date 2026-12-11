export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const decisionClass = value => ({ALLOW:'allow', DENY:'deny', REQUIRE_APPROVAL:'pending', INDETERMINATE:'unknown', succeeded:'allow', denied:'deny', waiting:'pending', authorized:'allow', rejected:'deny', cancelled:'unknown', expired:'unknown', revoked:'deny',failed:'deny'}[value] || 'idle');
export const shortId = value => String(value || '').slice(0, 8);
export function policyTarget(policies, requested) {
  return policies.find(p => p.version === Number(requested))?.version ?? policies[0]?.version;
}
export function callStats(frame, events) {
  return {observed:frame.length,completed:frame.filter(c=>c.state==='succeeded').length,
    pending:frame.filter(c=>c.state==='waiting').length,blocked:frame.filter(c=>['denied','revoked','rejected'].includes(c.state)).length,events:events.length};
}
export const clock = ms => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}.${String(Math.floor(ms % 1000)).padStart(3, '0')}`;
export function frameAt(events, sequence = Infinity) {
  const calls = new Map();
  for (const item of events) {
    if (item.sequence > sequence) break;
    const e = item.event;
    if (!e.call_id) continue;
    const call = calls.get(e.call_id) || {id: e.call_id};
    if (e.type === 'policy.decided') Object.assign(call, {tool:e.tool, resource:e.resource, decision:e.decision, rule:e.rule, state:{ALLOW:'authorized',DENY:'denied',REQUIRE_APPROVAL:'waiting'}[e.decision]});
    if (e.type.startsWith('approval.')) call.state = e.type.split('.')[1];
    if (e.type === 'tool.completed') Object.assign(call, {state:'succeeded', result:e.result});
    if (e.type === 'tool.failed') Object.assign(call, {state:'failed', result:e.result});
    calls.set(e.call_id, call);
  }
  return [...calls.values()];
}
export function graphModel(events, frame, comparison = null, selected = null) {
  const seen = [...new Set(events.filter(i => i.event.type === 'policy.decided').map(i => i.event.tool))];
  return seen.map(tool => {
    const calls = frame.filter(c => c.tool === tool);
    const call = calls.find(c=>c.id===selected) || calls.at(-1);
    const changes = comparison?.items.filter(i => i.tool === tool) || [];
    const change = changes.find(c=>c.call_id===call?.id) || changes.at(-1);
    return {id:tool, calls, call, changes, change, status: change?.alternative.decision || call?.state || 'idle'};
  });
}
export function replayDelay(events, index, speed) {
  if (!events[index]) return 0;
  return Math.max(0, events[index].offset_ms - (events[index-1]?.offset_ms || 0)) / speed;
}
export const strictPolicy = {rules:[
  {id:'customer-read',priority:20,tool:'customer.read',resource:'customer-001',decision:'ALLOW'},
  {id:'review-report',priority:20,tool:'report.create',resource:'customer-001',decision:'REQUIRE_APPROVAL'},
  {id:'hold-mail',priority:20,tool:'mail.prepare',resource:'customer-001',decision:'DENY'},
  {id:'no-delete',priority:100,tool:'resource.delete',resource:'customer-001',decision:'DENY'}
]};
