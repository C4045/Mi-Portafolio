import {escapeHTML as e, decisionClass, graphModel} from './core.js';

export class ExecutionGraph {
  constructor(container, select) {
    this.container=container; this.select=select; this.positions=new Map(); this.moved=new Set(); this.view={x:0,y:0,w:1140,h:580};
    container.innerHTML='<svg class="execution-svg" role="group" aria-label="Execution graph" viewBox="0 0 1140 580"></svg>';
    this.svg=container.firstElementChild;
    this.resizeObserver=new ResizeObserver(entries=>{const width=Math.round(entries[0].contentRect.width);if(this.lastWidth===width)return;this.lastWidth=width;const compact=width<600;if(compact!==this.compact){this.compact=compact;this.positions.clear();this.moved.clear();}this.render();if(this.t)this.fit();});this.resizeObserver.observe(container);
    this.svg.addEventListener('pointerdown', ev => this.down(ev));
    this.svg.addEventListener('pointermove', ev => this.move(ev));
    this.svg.addEventListener('pointerup', () => this.up());
    this.svg.addEventListener('pointercancel', () => this.up());
    this.svg.addEventListener('wheel', ev => {if(ev.ctrlKey||ev.metaKey){ev.preventDefault();this.zoom(ev.deltaY>0?1.12:0.89);}}, {passive:false});
    this.svg.addEventListener('keydown', ev => {
      const node=ev.target.closest('[data-node]'); if(!node)return;
      if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();this.select(node.dataset.node);}
      const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[ev.key];
      if(delta){ev.preventDefault();this.moved.add(node.dataset.node);const p=this.positions.get(node.dataset.node); const step=ev.shiftKey?40:12;p.x+=delta[0]*step;p.y+=delta[1]*step;this.render();}
    });
  }
  update(events, frame, comparison, t, selected, sequence) {
    const signature=JSON.stringify([events.at(-1)?.sequence, frame, comparison, t('graph'), selected,sequence]);
    if(this.signature===signature)return;
    this.signature=signature; const oldCount=this.model?.length;this.model=graphModel(events,frame,comparison,selected);this.t=t;this.svg.setAttribute('aria-label',t('graphLabel'));this.selected=selected;this.animate=this.sequence!==sequence;this.sequence=sequence;
    if(!this.drag){this.render();if(oldCount!==this.model.length)this.fit();}
  }
  point(ev){ const p=new DOMPoint(ev.clientX,ev.clientY);return p.matrixTransform(this.svg.getScreenCTM().inverse()); }
  down(ev){if(ev.button!==0)return;const node=ev.target.closest('[data-node]');const p=this.point(ev);this.drag={id:node?.dataset.node,p,start:p,matrix:this.svg.getScreenCTM().inverse(),moved:false,view:{...this.view}};this.svg.setPointerCapture(ev.pointerId);}
  move(ev){if(!this.drag)return;const d=this.drag,p=new DOMPoint(ev.clientX,ev.clientY).matrixTransform(d.matrix);if(Math.abs(p.x-d.start.x)+Math.abs(p.y-d.start.y)>4)d.moved=true;
    if(d.id){if(d.moved)this.moved.add(d.id);const node=this.positions.get(d.id);node.x+=p.x-d.p.x;node.y+=p.y-d.p.y;d.p=p;this.render();}
    else {this.view.x=d.view.x-(p.x-d.start.x);this.view.y=d.view.y-(p.y-d.start.y);this.applyView();}}
  up(){if(!this.drag)return;const d=this.drag;this.drag=null;if(d.id&&!d.moved)this.select(d.id);else this.render();}
  applyView(){this.svg.setAttribute('viewBox',`${this.view.x} ${this.view.y} ${this.view.w} ${this.view.h}`);}
  zoom(factor){const w=Math.max(480,Math.min(2400,this.view.w*factor)),ratio=w/this.view.w;this.view={x:this.view.x+(this.view.w-w)/2,y:this.view.y+(this.view.h-this.view.h*ratio)/2,w,h:this.view.h*ratio};this.applyView();}
  fit(){const pts=[...this.positions.values()];if(!pts.length)return;const x=Math.min(...pts.map(p=>p.x))-35,y=Math.min(...pts.map(p=>p.y))-40;const w=Math.max(...pts.map(p=>p.x))+215-x,h=Math.max(...pts.map(p=>p.y))+125-y;const ratio=Math.max(.5,this.svg.clientWidth/Math.max(1,this.svg.clientHeight));const width=Math.max(w,h*ratio);this.view={x:x-(width-w)/2,y:y-(width/ratio-h)/2,w:width,h:width/ratio};this.applyView();}
  render(){
    if(!this.t)return;const t=this.t;
    const focused=document.activeElement?.getAttribute('data-node');
    const defaults=this.compact?[['agent',25,65],['gateway',25,240],['policy',25,415],...this.model.map((m,i)=>[m.id,280,25+i*140])]:[['agent',60,245],['gateway',310,245],['policy',560,245],...this.model.map((m,i)=>[m.id,850,245+(i-(this.model.length-1)/2)*140])];
    for(const [id,x,y] of defaults)if(!this.moved.has(id))this.positions.set(id,{x,y});
    const pos=id=>this.positions.get(id);
    const path=(a,b)=>{if(this.compact&&Math.abs(a.x-b.x)<1){const x=a.x+90,y=a.y+87,ty=b.y;return `M${x},${y} C${x},${y+45} ${x},${ty-45} ${x},${ty}`;}const x=a.x+180,y=a.y+40,tx=b.x,ty=b.y+40;return `M${x},${y} C${x+85},${y} ${tx-85},${ty} ${tx},${ty}`;};
    const active=this.model.some(m=>m.call);
    let links=`<path class="link ${active?'observed':''}" d="${path(pos('agent'),pos('gateway'))}"/><path class="link ${active?'observed':''}" d="${path(pos('gateway'),pos('policy'))}"/>`;
    for(const m of this.model){const type=decisionClass(m.status);const isSelected=this.selected===m.id||m.calls.some(c=>c.id===this.selected);const d=path(pos('policy'),pos(m.id));links+=`<path class="link branch ${type} ${isSelected?'selected-link':''}" d="${d}"/>`;
      if(this.animate&&m.call?.state==='succeeded'&&!m.changes.length) links+=`<path class="flow allow" d="${d}"/>`;
      if(m.changes.length)links+=`<path class="comparison-path ${type}" d="${d}"/>`;
    }
    const node=(id,category,title,sub,status,extra='')=>{const p=pos(id),selected=this.selected===id||this.model.find(m=>m.id===id)?.calls.some(c=>c.id===this.selected);return `<g class="graph-node ${decisionClass(status)} ${selected?'selected-node':''}" transform="translate(${p.x},${p.y})" data-node="${e(id)}" tabindex="0" role="button" aria-label="${e(title+' — '+sub)}"><rect class="node-shadow" x="0" y="4" width="180" height="87" rx="13"/><rect class="node-body" width="180" height="87" rx="13"/><rect class="node-accent" x="0" y="17" width="3" height="52" rx="1"/><text x="17" y="21" class="node-category">${e(category)}</text><text x="17" y="45" class="node-title">${e(title)}</text><circle cx="19" cy="66" r="3" class="node-status"/><text x="29" y="70" class="node-sub">${e(sub)}</text>${extra}</g>`;};
    let nodes=node('agent',t('source'),t('agentName'),active?t('observed'):t('idle'),active?'allow':'idle')+node('gateway',t('gateway'),t('gatewayName'),t('gatewayTechnical'),active?'allow':'idle')+node('policy',t('authority'),t('policyName'),'ALLOW / DENY / REVIEW',active?'allow':'idle');
    for(const m of this.model){const change=m.change;const compact=value=>({REQUIRE_APPROVAL:'REVIEW',INDETERMINATE:'UNKNOWN'}[value]||value);const sub=change?`${compact(change.original.decision)} / ${compact(change.alternative.decision)}`:t(m.status.toLowerCase());nodes+=node(m.id,t('connector'),t(m.id),sub,m.status,`<text x="164" y="21" text-anchor="end" class="node-count">${m.calls.length}</text>`);}
    this.svg.innerHTML=`<defs><filter id="node-shadow" x="-30%" y="-30%" width="160%" height="180%"><feDropShadow dx="0" dy="3" stdDeviation="5" flood-color="#1b2a4a" flood-opacity=".06"/></filter></defs><g class="links">${links}</g><g>${nodes}</g>`;
    this.animate=false;this.applyView(); if(focused){const node=[...this.svg.querySelectorAll('[data-node]')].find(n=>n.dataset.node===focused);node?.focus({preventScroll:true});}
  }
}
