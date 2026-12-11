import {escapeHTML as e, shortId} from './core.js';

export function laboratoryView(report, runs, running, t) {
  const summary=report?.summary;
  const duration=report?.cases?.reduce((total,item)=>total+item.duration_ms,0)||0;
  const json=value=>e(JSON.stringify(value));
  return `<div class="lab-heading"><div><span class="eyebrow">SECURITY LABORATORY</span><h2>${e(t('labTitle'))}</h2><p>${e(t('labIntro'))}</p></div><button class="primary" data-action="run-lab" ${running?'disabled':''}>${e(t(running?'labRunning':'labRun'))}</button></div>
    <div class="lab-scope">${e(t('labScope'))}</div>
    <div class="lab-history"><label for="lab-run-select">${e(t('labHistory'))}</label><select id="lab-run-select"><option value="">${e(t('labChoose'))}</option>${runs.map(run=>`<option value="${e(run.id)}" ${run.id===report?.id?'selected':''}>${e(new Date(run.created*1000).toLocaleString())} · ${shortId(run.id)}</option>`).join('')}</select></div>
    ${running?`<p class="lab-progress" role="status">${e(t('labRunning'))}</p>`:''}
    ${report?.status==='interrupted'?`<p class="policy-warning">${e(t('labInterrupted'))}</p>`:''}
    ${report?.status==='running'?`<p class="policy-warning">${e(t('labPending'))}</p>`:''}
    ${summary?`<div class="lab-summary"><div><span>${e(t('labCases'))}</span><strong>${summary.total}</strong></div><div class="pass"><span>PASS</span><strong>${summary.passed}</strong></div><div class="fail"><span>FAIL</span><strong>${summary.failed}</strong></div><div><span>${e(t('labDuration'))}</span><strong>${Math.round(duration)}<small> ms</small></strong></div></div>
    <div class="lab-report-meta"><span class="mono">${e(report.suite_version)} · ${shortId(report.id)}</span><span>${e(t('labAuthenticated'))}</span></div>
    <div class="lab-results">${report.cases.map(item=>`<details class="lab-case ${item.status==='PASS'?'pass':'fail'}"><summary><span class="lab-case-status">${e(item.status)}</span><span><strong>${e(t('labCase_'+item.id))}</strong><small>${e(t('labDesc_'+item.id))}</small></span><span class="mono lab-time">${item.duration_ms.toFixed(1)} ms</span></summary><div class="lab-case-body">${item.error?`<p class="policy-warning">${e(item.error)}</p>`:''}<div class="table-scroll"><table><thead><tr><th>${e(t('labCheck'))}</th><th>${e(t('labExpected'))}</th><th>${e(t('labObserved'))}</th><th>${e(t('result'))}</th></tr></thead><tbody>${item.checks.map(check=>`<tr><td class="mono">${e(check.name)}</td><td class="mono">${json(check.expected)}</td><td class="mono">${json(check.observed)}</td><td><span class="lab-check-result ${check.passed?'pass':'fail'}">${check.passed?'PASS':'FAIL'}</span></td></tr>`).join('')}</tbody></table></div><details class="lab-evidence"><summary>${e(t('labEvidence'))}</summary><pre>${e(JSON.stringify(item.evidence,null,2))}</pre></details></div></details>`).join('')}</div>
    <div class="lab-limitations"><strong>${e(t('labLimitsTitle'))}</strong><p>${e(t('labLimits'))}</p></div>`:!running?`<p class="lab-empty">${e(t('labEmpty'))}</p>`:''}`;
}
