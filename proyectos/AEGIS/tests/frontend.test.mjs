import test from 'node:test';
import assert from 'node:assert/strict';
import {frameAt,graphModel,policyTarget,callStats,escapeHTML,replayDelay} from '../web/core.js';
import {dictionaries} from '../web/i18n.js';
import {translate} from '../web/i18n.js';
import {laboratoryView} from '../web/lab.js';

const events=[
  {sequence:10,offset_ms:0,event:{type:'execution.started'}},
  {sequence:11,offset_ms:100,event:{type:'policy.decided',call_id:'one',tool:'mail.prepare',resource:'customer-001',decision:'REQUIRE_APPROVAL',rule:'review'}},
  {sequence:12,offset_ms:300,event:{type:'approval.authorized',call_id:'one'}},
  {sequence:13,offset_ms:301,event:{type:'tool.completed',call_id:'one',result:{kind:'mail.prepare',artifact_id:'report'}}},
];
test('seeking does not leak the later approval into a historical frame',()=>{
  assert.deepEqual(frameAt(events,10),[]);
  assert.equal(frameAt(events,11)[0].state,'waiting');
  assert.equal(frameAt(events,13)[0].state,'succeeded');
  assert.equal(frameAt(events,11)[0].result,undefined);
});
test('graph reflects observed requests and alternative policy decisions',()=>{
  const comparison={items:[{tool:'mail.prepare',alternative:{decision:'DENY'}}]};
  assert.equal(graphModel(events,frameAt(events,11))[0].status,'waiting');
  assert.equal(graphModel(events,frameAt(events),comparison)[0].status,'DENY');
  assert.equal(graphModel(events,[],null)[0].calls.length,0);
});
test('newly published policy is selected over the previous dropdown value',()=>{
  assert.equal(policyTarget([{version:2},{version:1}],2),2);
  assert.equal(policyTarget([{version:3}],99),3);
  assert.equal(policyTarget([],null),undefined);
});
test('metrics count completed operations after human approval',()=>{
  assert.equal(callStats(frameAt(events,11),events).pending,1);
  assert.equal(callStats(frameAt(events,13),events).completed,1);
  assert.equal(callStats(frameAt(events,13),events).pending,0);
});
test('recorded timing scales with speed and does not invent delays',()=>{
  assert.equal(replayDelay(events,2,2),100);
  assert.equal(replayDelay(events,3,1),1);
});
test('untrusted labels are escaped before HTML and SVG rendering',()=>{
  assert.equal(escapeHTML('<img src=x onerror="attack()">'), '&lt;img src=x onerror=&quot;attack()&quot;&gt;');
});
test('all interface dictionary entries exist in both languages',()=>{
  assert.deepEqual(Object.keys(dictionaries.es).sort(),Object.keys(dictionaries.en).sort());
});
test('selecting an older call shows its own outcome rather than a later call to the same tool',()=>{
  const frame=[{id:'old',tool:'mail.prepare',state:'denied'},{id:'new',tool:'mail.prepare',state:'succeeded'}];
  assert.equal(graphModel(events,frame,null,'old')[0].status,'denied');
  assert.equal(graphModel(events,frame)[0].status,'succeeded');
});
test('failed tools remain failures when seeking through recorded history',()=>{
  const failed=[...events.slice(0,2),{sequence:12,offset_ms:120,event:{type:'tool.failed',call_id:'one',result:{error:'connector_unavailable'}}}];
  assert.equal(frameAt(failed,12)[0].state,'failed');
  assert.equal(frameAt(failed,11)[0].state,'waiting');
});
test('laboratory shows real failure status and escapes recorded evidence',()=>{
  const report={id:'abc',suite_version:'defensive-v1',summary:{total:1,passed:0,failed:1},cases:[
    {id:'baseline',status:'FAIL',duration_ms:10,error:'<script>not-code</script>',checks:[{name:'effect',observed:0,expected:1,passed:false}],evidence:{note:'<unsafe>'}},
  ]};
  const html=laboratoryView(report,[],false,key=>translate('en',key));
  assert.ok(html.includes('FAIL'));
  assert.ok(html.includes('&lt;script&gt;not-code&lt;/script&gt;'));
  assert.ok(!html.includes('<unsafe>'));
  assert.ok(html.includes('no external targets'));
});
