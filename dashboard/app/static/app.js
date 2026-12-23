"use strict";

const $ = id => document.getElementById(id);
const all = query => [...document.querySelectorAll(query)];
const label = Object.fromEntries([...$("category").options].slice(1).map(o=>[o.value,o.text]));
const pretty = str => str.charAt(0).toUpperCase()+str.slice(1).replaceAll("_"," ");
const names = ["total","pending","confirmed","dismissed"];
const standalone = document.documentElement.dataset.offline==="true" || location.protocol==="file:";
const PAGE = 6;
const clock = new Intl.DateTimeFormat("en-GB",{hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const shortDate = new Intl.DateTimeFormat("en-GB",{day:"numeric",month:"short"});
const longDate = new Intl.DateTimeFormat("en-US",{weekday:"long",month:"long",day:"numeric",year:"numeric"});
const stamp = t => shortDate.format(new Date(t))+" · "+clock.format(new Date(t));
const cap = (v,a,b) => Math.min(Math.max(v,a),b);
let page = "home", demo = null, offset = 0, selected = null, snapshot, graph;
let connected = false, signedIn = false, saving = false, busy = false, revision = 0, generation = 0;
let poll, typing, toastTimer, pendingRead, lastRows, lastGraph, cameraMap = new Map();

const wideScreen = matchMedia("(min-width: 931px)");
let statusFilter = "", autoSelect = true, openedStatus, finalChoice;
const drafts = new Map();
const inQueue = () => page==="alerts" && wideScreen.matches;
const updateButtons = () => {
  for(const key of ["confirm","dismiss","save"]) $(key).disabled=saving || !connected;
  for(const key of ["q","category","priority","period","reset","prev","next","close-detail","note"]){
    if(saving && !$(key).disabled){
      $(key).dataset.frozen="true";
      $(key).disabled=true;
    }else if(!saving && $(key).dataset.frozen){
      delete $(key).dataset.frozen;
      $(key).disabled=false;
    }
  }
};

function node(tag,value,css) {
  const n = document.createElement(tag);
  if(value!=null) n.textContent=value;
  if(css) n.className=css;
  return n;
}
function svg(tag,attrs={},text) {
  const n=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
  if(text!=null) n.textContent=text;
  return n;
}
function icon(name){
  const v=svg("svg",{"aria-hidden":true});
  v.append(svg("use",{href:"#i-"+name}));
  return v;
}
function tile(key){
  const t=node("span",null,"tile "+key);
  t.append(icon(key));
  return t;
}
function toast(message){
  $("toast").textContent=message;
  $("toast").hidden=false;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$("toast").hidden=true,3400);
}
function line(points){
  let d="M"+points[0].join(" ");
  for(let i=1;i<points.length;i++){
    const [x,y]=points[i],[a,b]=points[i-1], step=(x-a)*.42;
    d+=" C"+[a+step,b,x-step,y,x,y].join(" ");
  }
  return d;
}
function area(v,pts,base,id,color,opacity,stroke){
  const g=svg("linearGradient",{id,x1:"0%",x2:"0%",y1:"0%",y2:"100%"});
  g.append(svg("stop",{offset:"0%","stop-color":color,"stop-opacity":opacity}),
           svg("stop",{offset:"100%","stop-color":color,"stop-opacity":0}));
  const d=line(pts);
  v.append(g,svg("path",{d:d+" L"+pts.at(-1)[0]+" "+base+" H"+pts[0][0]+"Z",fill:"url(#"+id+")"}),
      svg("path",{d,stroke:color,"stroke-width":stroke,fill:"none","vector-effect":"non-scaling-stroke"}));
}
function aggregate(items,hours,now){
  const series=Object.fromEntries([...names,"high"].map(k=>[k,Array(24).fill(0)]));
  const categories={};
  for(const a of items){
    const i=cap(Math.floor(24-(now-Date.parse(a.received_at))*24/(hours*3600000)),0,23);
    series.total[i]++;
    if(names.includes(a.status)) series[a.status][i]++;
    if(a.review_level==="high") series.high[i]++;
    categories[a.detected_object]=(categories[a.detected_object]||0)+1;
  }
  return {series,categories,hours,now};
}

function categories(counts){
  const keys=Object.keys(label).sort((a,b)=>(counts[b]||0)-(counts[a]||0));
  const peak=Math.max(1,...Object.values(counts));
  $("legend-list").replaceChildren(...keys.map(key=>{
    const n=counts[key]||0;
    const item=node("button",null,key),track=node("span",null,"bar-track"),meter=node("i");
    meter.style.width=(n*100/peak)+"%";
    track.append(meter);
    item.append(icon(key),node("span",label[key]),track,node("b",n.toLocaleString("en-US")));
    item.onclick=()=>navigate("alerts",{category:key});
    item.setAttribute("aria-label","View "+n+" "+label[key]+" alerts");
    return item;
  }));
}
function timeline(){
  const host=$("timeline");
  if(!graph || !host.clientWidth || page!=="home") return;
  const W=host.clientWidth,H=host.clientHeight;
  const v=svg("svg",{viewBox:"0 0 "+W+" "+H});
  const {series,hours,now}=graph;
  const step=Math.max(1,Math.ceil(Math.max(...series.total)/3));
  const left=step>=250?47:29,right=W-18,bottom=H-26,top=15, width=right-left;
  const x=i=>left+width*i/23, y=n=>bottom-(bottom-top)*n/(step*3);
  for(let i=0;i<=3;i++){
    const yy=y(step*i);
    v.append(svg("path",{d:"M"+left+" "+yy+" H"+right,stroke:"#cbded6","stroke-width":1,"stroke-dasharray":i?"3 5":"0"}),
      svg("text",{x:left-10,y:yy+4,"text-anchor":"end"},step*i));
  }
  const time=i=>now-hours*3600000*(23-i)/24;
  const formatTime=i=>hours>96?shortDate.format(time(i)):clock.format(time(i));
  const ticks=W<325?[0,8,16,23]:W<460?[0,6,12,18,23]:[0,4,8,12,16,20,23];
  for(const i of ticks) v.append(svg("text",{x:x(i)+(i===23?8:0),y:H-3,"text-anchor":i===23?"end":"middle"},formatTime(i)));
  const pts=series.total.map((n,i)=>[x(i),y(n)]);
  area(v,pts,bottom,"line-fade","#087658",.23,2.5);
  if(series.total.some(Boolean)){
    v.append(svg("path",{d:line(series.high.map((n,i)=>[x(i),y(n)])),stroke:"#53796b","stroke-width":2,"stroke-dasharray":"5 5"}));
    v.append(svg("circle",{cx:right,cy:pts[23][1],r:9,fill:"#00845c1c"}),svg("circle",{cx:right,cy:pts[23][1],r:4.6,fill:"#087658",stroke:"#f3fffb","stroke-width":1.8}));
  }
  const tip=svg("g",{class:"tooltip"});
  v.append(tip);
  let focus=23;
  function show(i){
    focus=cap(i,0,23);
    const [xx,yy]=pts[focus];
    const tx=cap(xx-76,0,W-157),ty=yy>76?yy-70:yy+10;
    const range=hours>24?stamp(time(focus)):clock.format(time(focus-1))+" – "+clock.format(time(focus));
    const value=series.total[focus]+" alerts · "+series.high[focus]+" high";
    tip.replaceChildren(svg("path",{d:"M"+xx+" "+top+" V"+bottom,"stroke-width":1,"stroke-dasharray":"3 3",stroke:"#76aa9a"}),
      svg("circle",{cx:xx,cy:yy,r:4.5,fill:"#087658",stroke:"white","stroke-width":1.8}),
      svg("rect",{x:tx,y:ty,rx:9,width:155,height:56,fill:"#102d24",stroke:"#356554","stroke-width":1}),
      svg("text",{x:tx+12,y:ty+21},range),svg("text",{x:tx+12,y:ty+41,class:"tip"},value));
    host.setAttribute("aria-label",range+" "+value);
  }
  v.onpointermove=e=>show(Math.round((e.clientX-v.getBoundingClientRect().left-left)/width*23));
  v.onpointerleave=host.onblur=()=>tip.replaceChildren();
  host.onfocus=()=>show(focus);
  host.onkeydown=e=>{
    if(["ArrowLeft","ArrowRight"].includes(e.key)){
      e.preventDefault();show(focus+(e.key==="ArrowLeft"?-1:1));
    }
  };
  host.replaceChildren(v);
}
new ResizeObserver(timeline).observe($("timeline"));

function row(a){
  const tr=node("tr"),first=node("td"),button=node("button");
  const desc=node("span",label[a.detected_object]||"Other");
  button.append(tile(a.detected_object),desc);
  button.setAttribute("aria-label","Open "+desc.textContent+" alert "+a.alert_id+" · "+pretty(a.status));
  if(page==="alerts" && !statusFilter) desc.append(node("small",pretty(a.status)));
  first.append(button);
  const cam=node("td",cameraMap.get(a.camera_id)?.name||a.camera_id);
  const time=node("td",clock.format(Date.parse(a.timestamp)),"time");
  time.title=stamp(a.timestamp);
  if(Number($("period").value)>24)time.append(node("small",shortDate.format(Date.parse(a.timestamp))));
  const priority=node("td",null,"priority"),level=node("span",null,"level "+a.review_level);
  if(a.review_level==="high")level.append(icon("flag"));
  level.append(pretty(a.review_level));
  priority.append(level);
  tr.dataset.id=a.alert_id;
  if(page==="home"){
    const status=node("td",null,"status"),state=node("span",null,"pill "+a.status),action=node("td");
    state.append(icon({pending:"clock",confirmed:"tick",dismissed:"x"}[a.status]),pretty(a.status));
    status.append(state);
    action.append(icon("next"));
    tr.append(first,cam,time,priority,status,action);
  }else tr.append(first,cam,priority,time);
  tr.onclick=()=>openAlert(a);
  return tr;
}
function cameras(){
  if(!snapshot || page!=="cameras")return;
  const sources=snapshot.cameras;
  const filter=$("cam-filter").value;
  const subset=sources.filter(c=>!filter || c.state===filter);
  const states=["online","stale","offline"];
  $("cam-summary").replaceChildren(...states.map(key=>{
    const button=node("button");
    button.append(node("span",pretty(key),"state "+key),node("strong",sources.filter(c=>c.state===key).length));
    button.setAttribute("aria-pressed",String(key===filter));
    button.onclick=()=>{$("cam-filter").value=filter===key?"":key;cameras()};
    return button;
  }));
  const cards=subset.map(source=>{
    const el=node("article",null,"camera"), title=node("h3");
    title.append(icon("cam"),node("span",source.name||source.camera_id));
    const hint=(source.name?source.camera_id+" · ":"")+"Last seen "+stamp(source.last_seen);
    const view=node("button","View alerts","link");
    view.append(icon("arrow"));
    view.onclick=()=>navigate("alerts",{q:source.camera_id});
    el.append(title,node("span",pretty(source.state),"state "+source.state),node("small",hint),view);
    return el;
  });
  if(!cards.length)cards.push(node("p",filter?"No cameras match this state.":"Waiting for camera updates."));
  $("cameras").replaceChildren(...cards);
  $("cam-title").textContent="Camera status ("+subset.length+")";
}
function demoPage(){
  const hours=Number($("period").value),now=demo.now;
  const base=demo.alerts.filter(a=>Date.parse(a.received_at)>now-hours*3600000);
  const counts={total:base.length,pending:0,confirmed:0,dismissed:0};
  base.forEach(a=>counts[a.status]++);
  const q=$("q").value.trim().toLowerCase(), status=statusFilter;
  const category=$("category").value, level=$("priority").value;
  const matches=base.filter(a=>(!status || status===a.status) && (!level || level===a.review_level) &&
    (!category || category===a.detected_object) &&
    (!q || [a.alert_id,a.camera_id,a.event_type,label[a.detected_object],
       demo.cameras.find(c=>c.camera_id===a.camera_id)?.name].some(s=>s?.toLowerCase().includes(q))));
  return {items:page==="home"?base:matches.slice(offset,offset+PAGE),total:matches.length,counts,
    cameras:demo.cameras,retention_hours:hours,server_time:new Date(now).toISOString()};
}
function periods(hours){
  const sel=$("period");
  if(sel.dataset.max===String(hours)) return;
  const values=[...new Set([hours,24,12,6].filter(h=>h<=hours))];
  sel.replaceChildren(...values.map(h=>new Option("Last "+h+(h===1?" hour":" hours"),h)));
  sel.dataset.max=String(hours);
  sel.value=String(hours);
}

function markSelection(){
  for(const tr of all("#rows tr")){
    const active=tr.dataset.id===selected;
    tr.classList.toggle("selected",active);
    if(active) tr.querySelector("button").setAttribute("aria-current","true");
    else tr.querySelector("button").removeAttribute("aria-current");
  }
}
function drawTabs(){
  for(const tab of all("[data-status]")){
    tab.setAttribute("aria-pressed",String(statusFilter===tab.dataset.status));
  }
}
function render(data){
  if(!demo && snapshot && data.latest_pending && data.latest_pending!==snapshot.latest_pending &&
     data.counts.pending>snapshot.counts.pending)toast("New alert awaiting review");
  snapshot=data;
  cameraMap=new Map(data.cameras.map(c=>[c.camera_id,c]));
  for(const id of ["workspace","rail","tools","crumbs"])$(id).hidden=false;
  $("login").hidden=$("loading").hidden=$("failure").hidden=true;
  $("mode").textContent=demo?"Demo data":"Live data";
  $("source").className=demo?"demo":"live";
  $("nav-count").textContent=" "+data.counts.pending+" pending";
  periods(demo?24:data.retention_hours);
  const now=Date.parse(data.server_time);
  $("subtitle").textContent=longDate.format(now)+" · "+clock.format(now);
  $("connection").textContent=demo?"Demo data · Resets on reload":"Connected · Updates automatically";
  $("connection").className=demo?"demo":"live";
  updateButtons();
  for(const key of names){
    const count=data.counts[key].toLocaleString("en-US");
    $(key).textContent=count;
    $("count-"+key).textContent=count;
  }
  if(page==="cameras"){
    const key=JSON.stringify([data.cameras,$("cam-filter").value]);
    if(key!==lastRows){cameras();lastRows=key}
    return;
  }
  if(page==="home"){
    const key=JSON.stringify([data.charts||data.items,data.retention_hours,Math.floor(now/60000)]);
    if(key!==lastGraph){
      graph=demo?aggregate(data.items,data.retention_hours,now):{...data.charts,now};
      lastGraph=key;
      categories(graph.categories);
      timeline();
    }
  }
  const items=page==="home"?data.items.slice(0,4):data.items;
  const fingerprint=page+statusFilter+JSON.stringify(items);
  if(fingerprint!==lastRows){
    $("rows").replaceChildren(...items.map(row));
    lastRows=fingerprint;
  }
  if(!saving && !$("final-check").open){
    const active=items.find(a=>a.alert_id===selected);
    if(active && active.status!==openedStatus)openAlert(active,true);
    if(selected && !active && inQueue() && drafts.has(selected)){
      toast("The list changed. Your draft is kept in this tab.");
    }
    if(inQueue()){
      if(selected && !active)closeDetail(true);
      if(!selected && autoSelect && items.length)openAlert(items[0],true);
    }
  }
  markSelection();
  const filtered=["q","category","priority"].some(id=>$(id).value.trim());
  const filtersActive=Number(!!$("category").value)+Number(!!$("priority").value);
  $("toggle-filters").classList.toggle("active",filtersActive>0);
  $("toggle-filters").querySelector("span").textContent=filtersActive?"Filters ("+filtersActive+")":"Filters";
  $("empty").hidden=items.length>0;
  $("empty-title").textContent=filtered?"No matching alerts":statusFilter?"No "+statusFilter+" alerts":"No alerts yet";
  $("empty-description").textContent=filtered?"Try another search or reset the filters.":statusFilter?"Select a different status or time range.":"New alerts will appear here when the policy service sends them.";
  $("reset").disabled=saving || !filtered;
  $("pager").hidden=page!=="alerts"||!items.length;
  $("prev").disabled=saving || !offset;
  $("next").disabled=saving || offset+items.length>=data.total;
  const range=items.length?(offset+1)+"–"+(offset+items.length)+" of "+data.total:"0 of 0";
  $("range").textContent=range+(statusFilter?" "+statusFilter:"")+(data.total===1?" alert":" alerts");
}
function clearFilters(){
  for(const id of ["q","category","priority","cam-filter"])$(id).value="";
  statusFilter="";
  offset=0;
}
function showFilters(expanded){
  $("filter-list").hidden=!expanded;
  $("toggle-filters").setAttribute("aria-label",expanded?"Hide filters":"Show filters");
  $("toggle-filters").setAttribute("aria-expanded",String(expanded));
}
function layout(target){
  page=target;
  document.body.dataset.screen=page;
  $("title").textContent={home:"Campus overview",alerts:"Review queue",cameras:"Cameras"}[page];
  $("crumb").textContent={home:"Overview",alerts:"Alerts",cameras:"Cameras"}[page];
  document.title="SafeCampus AI · "+$("title").textContent;
  for(const b of all("[data-page]")){
    if(b.dataset.page===page)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  for(const id of ["home","recent-head","stats","queue"])$(id).hidden=page!=="home";
  document.querySelector(".waves").toggleAttribute("hidden",page!=="home");
  for(const id of ["tabs","filters"])$(id).hidden=page!=="alerts";
  $("sources").hidden=page!=="cameras";
  $("content").hidden=$("time-control").hidden=page==="cameras";
  $("inspector").hidden=!inQueue();
  const headers=page==="home"?["Category","Camera","Time","Priority","Status",""]:["Alert","Camera","Priority","Time"];
  $("columns").replaceChildren(...headers.map(t=>node("th",t)));
  showFilters(Boolean($("category").value || $("priority").value));
  drawTabs();
  lastRows=lastGraph=null;
}
function navigate(target,filters={}){
  if(saving)return toast("Please wait for your decision to finish.");
  clearTimeout(typing);
  closeDetail(true);
  clearFilters();
  for(const [id,value] of Object.entries(filters)){
    if(id==="status")statusFilter=value;
    else $(id).value=value;
  }
  layout(target);
  $("rows").replaceChildren();
  $("empty").hidden=$("pager").hidden=true;
  window.scrollTo(0,0);
  refresh();
}
async function api(path,options={},controller=new AbortController()){
  if(standalone || demo) throw new Error("Offline mode");
  const timer=setTimeout(()=>controller.abort(),9000);
  try{
    const res=await fetch("/api/v1"+path,{...options,credentials:"same-origin",cache:"no-store",
      headers:{"X-Review-UI":"1",...options.headers},signal:controller.signal,redirect:"error"});
    if(!res.ok) throw Object.assign(new Error("Request failed"),{
      status:res.status,retryAfter:Number(res.headers.get("Retry-After"))
    });
    return res.status===204?null:await res.json();
  }finally{clearTimeout(timer)}
}
function stopReads(){
  revision++;
  clearTimeout(poll);
  clearTimeout(typing);
  if(pendingRead) pendingRead.abort();
  pendingRead=null;
}

function clearScreen(){
  generation++;
  stopReads();
  connected=false;
  closeDetail(true);
  drafts.clear();
  for(const dialog of all("dialog[open]"))dialog.close();
  for(const id of ["rows","cameras","cam-summary","timeline","legend-list","subtitle","nav-count","toast","login-error","failure","connection","range"])$(id).replaceChildren();
  for(const key of names){$(key).textContent="—";$("count-"+key).textContent=""}
  for(const id of ["tools","rail","crumbs","workspace","login","toast","empty","pager","failure"])$(id).hidden=true;
  $("loading").hidden=false;
  $("final-text").textContent="";
  $("login-form").reset();
  periods(24);
  $("period").value="24";
  clearFilters();
  cameraMap.clear();
  snapshot=lastRows=lastGraph=graph=demo=null;
  layout("home");
}
function signInScreen(message=""){
  clearScreen();
  signedIn=false;
  $("loading").hidden=true;
  $("login").hidden=false;
  $("login-error").textContent=message;
  $("key").focus();
}
function expired(e){return e.status===401||e.status===403}
function rateLimitMessage(err){
  const seconds=err?.retryAfter;
  return Number.isFinite(seconds) && seconds>0 ?
    "Too many requests. Try again in "+seconds+" seconds." :
    "Too many requests. Please wait and try again.";
}
function errorText(e){
  return e.status===429?rateLimitMessage(e):"Could not reach the server. Check the connection and retry.";
}
async function refresh(){
  stopReads();
  const rev=revision;
  let backoff=0;
  try{
    let data;
    if(demo) data=demoPage();
    else{
      const params=new URLSearchParams({limit:page==="home"?4:PAGE,offset});
      if(page==="home") params.set("charts","true");
      if(snapshot && $("period").value!==String(snapshot.retention_hours)) params.set("hours",$("period").value);
      if(statusFilter) params.set("status",statusFilter);
      for(const id of ["q","category","priority"]) if($(id).value.trim()) params.set(id,$(id).value.trim());
      pendingRead=new AbortController();
      data=await api("/alerts?"+params,{},pendingRead);
      if(rev!==revision)return;
      signedIn=true;
    }
    if(offset>0&&offset>=data.total){offset=0;return refresh()}
    connected=true;
    render(data);
  }catch(e){
    if(rev!==revision)return;
    if(demo) throw e;
    if(expired(e))return signInScreen(signedIn?"Session expired. Please sign in again.":"");
    if(!snapshot)return signInScreen(errorText(e));
    if(e.status===429)backoff=cap(e.retryAfter||10,1,3600)*1000;
    connected=false;
    $("failure").hidden=false;
    $("failure").textContent=errorText(e)+" Displayed results may be out of date.";
    $("connection").textContent="Disconnected · Retrying";
    $("connection").className="connection offline";
    updateButtons();
  }finally{
    if(revision===rev){
      pendingRead=null;
      if(!demo && signedIn && !document.hidden) poll=setTimeout(refresh,backoff || (connected?1500:8000));
    }
  }
}
function startDemo(){
  if(!standalone)history.replaceState({demo:true},"",location.pathname);
  clearScreen();
  demo=makeDemo(Date.now());
  refresh();
}
async function connect(headers,openDemo=false){
  if(standalone || busy)return;
  history.replaceState(null,"",location.pathname);
  busy=true;
  clearScreen();
  const id=generation;
  try{
    if(headers)await api("/session",{method:"POST",headers});
    else{
      const res=await api("/session");
      if(!res.authenticated)return signInScreen();
    }
    if(id!==generation)return;
    signedIn=true;
    if(openDemo)startDemo();
    else await refresh();
  }catch(e){
    if(id===generation)signInScreen(expired(e)?
      (headers?.["X-Login-Ticket"]?"This sign-in link has expired. Enter your reviewer key.":"Check your reviewer key."):errorText(e));
  }finally{busy=false}
}

function closeDetail(advance=false){
  selected=null;
  openedStatus=null;
  finalChoice=null;
  autoSelect=advance;
  if($("detail-dialog").open)$("detail-dialog").close();
  if($("final-check").open)$("final-check").close();
  $("detail").hidden=true;
  $("pick-alert").hidden=false;
  $("inspector").append($("detail"));
  $("decision").reset();
  $("fields").replaceChildren();
  $("extra-fields").replaceChildren();
  $("alert-id").textContent=$("review-error").textContent="";
  markSelection();
}
function field(parent,key,value,ic="",type=""){
  if(!value)return;
  const dt=node("dt"),dd=node("dd",null,type);
  if(ic) dt.append(icon(ic));
  dt.append(key);
  dd.append(node("bdi",value));
  $(parent).append(dt,dd);
}
function openAlert(a,force=false){
  if(saving || !a || (selected===a.alert_id && !force))return;
  selected=a.alert_id;
  openedStatus=a.status;
  autoSelect=false;
  $("detail-icon").replaceChildren(tile(a.detected_object));
  $("detail-heading").textContent=(label[a.detected_object]||"Object")+" detected";
  $("alert-id").textContent=selected;
  $("fields").replaceChildren();
  $("extra-fields").replaceChildren();
  const source=cameraMap.get(a.camera_id);
  field("fields","Camera",source?.name?source.name+" / "+a.camera_id:a.camera_id,"cam");
  field("fields","Detected",stamp(a.timestamp),"clock");
  field("fields","Priority",pretty(a.review_level),"flag");
  field("fields","Status",a.status==="pending"?"Pending review":pretty(a.status),"bell",a.status);
  if(a.review){
    field("fields","Reviewer",a.review.reviewer);
    field("fields","Reviewed",stamp(a.review.reviewed_at));
    field("fields","Note",a.review.note);
    drafts.delete(selected);
  }
  field("extra-fields","Source",demo?"Demo data":"Live data");
  field("extra-fields","Event",pretty(a.event_type));
  field("extra-fields","Received",stamp(a.received_at));
  field("extra-fields","Temporary ID",a.temporary_person_id);
  field("extra-fields","Session",a.session_id);
  $("more-info").open=false;
  $("decision").hidden=a.status!=="pending";
  $("note").value=drafts.get(selected)||"";
  $("note").placeholder=demo?"Add context for this decision…":"Leave out names and personal identifiers.";
  $("consequence").textContent=demo?"Demo decisions stay in this tab.":"Live decisions are final. You’ll be asked to confirm.";
  $("review-error").textContent="";
  $("pick-alert").hidden=true;
  $("detail").hidden=false;
  if(inQueue()){
    $("inspector").append($("detail"));
  }else{
    $("detail-dialog").append($("detail"));
    if(!$("detail-dialog").open)$("detail-dialog").showModal();
  }
  updateButtons();
  markSelection();
}
$("note").oninput=()=>{if(selected)drafts.set(selected,$("note").value)};
$("detail-dialog").oncancel=e=>{e.preventDefault();if(!saving)closeDetail()};
$("close-detail").onclick=()=>{if(!saving)closeDetail()};
wideScreen.addEventListener("change",()=>{
  if(page!=="alerts"||saving)return;
  const current=snapshot?.items.find(a=>a.alert_id===selected);
  const modal=$("detail-dialog").open;
  closeDetail(true);
  $("inspector").hidden=!inQueue();
  if(inQueue() || modal)openAlert(current||snapshot?.items[0]);
});
$("decision").onsubmit=event=>{
  event.preventDefault();
  if(!selected || saving || !connected || openedStatus!=="pending")return;
  const choice=event.submitter?.value;
  if(!["confirmed","dismissed"].includes(choice))return;
  if(demo)return saveDecision(choice);
  finalChoice=choice;
  $("final-text").textContent="Mark "+selected+" as "+choice+"? This decision is final and will be saved to the live record.";
  $("final-check").showModal();
};
$("save").onclick=()=>{
  const choice=finalChoice;
  $("final-check").close();
  if(!demo && choice)saveDecision(choice);
};
async function saveDecision(decision){
  if(!selected || saving || !connected || openedStatus!=="pending")return;
  const id=selected,current=generation;
  const note=$("note").value.trim()||null;
  saving=true;
  updateButtons();
  try{
    if(demo){
      const item=demo.alerts.find(a=>a.alert_id===id);
      if(!item || item.status!=="pending")throw Object.assign(new Error(),{status:409});
      item.status=decision;
      item.review={decision,note,reviewer:"Demo reviewer",reviewed_at:new Date().toISOString()};
    }else{
      await api("/alerts/"+encodeURIComponent(id)+"/review",{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({decision,note})
      });
    }
    if(current!==generation)return;
    drafts.delete(id);
    closeDetail(true);
    toast((demo?"Demo alert ":"Alert ")+decision);
  }catch(e){
    if(current!==generation)return;
    if(expired(e))return signInScreen("Your session has expired.");
    if(e.status===429){
      $("review-error").textContent=rateLimitMessage(e);
    }else if(e.status===404||e.status===409){
      drafts.delete(id);
      closeDetail(true);
      toast(e.status===409?"Another reviewer has already decided this alert.":"This alert has expired.");
    }else{
      $("review-error").textContent="Could not verify your decision. Check the record before retrying.";
    }
  }finally{
    saving=false;
    updateButtons();
    if(current===generation)refresh()
  }
};

for(const b of all("[data-close]")) b.onclick=()=>b.closest("dialog").close();
for(const b of all("[data-page]")) b.onclick=()=>navigate(b.dataset.page,b.dataset.page==="alerts"?{status:"pending"}:{});
for(const b of all("[data-filter]")) b.onclick=()=>navigate("alerts",{status:b.dataset.filter});
for(const b of all("[data-status]")) b.onclick=()=>{
  if(saving)return;
  statusFilter=b.dataset.status;
  drawTabs();
  refilter();
};
$("all-alerts").onclick=()=>navigate("alerts");
$("queue").onclick=()=>navigate("alerts",{status:"pending"});
$("cam-filter").onchange=cameras;
$("toggle-filters").onclick=()=>showFilters($("filter-list").hidden);
$("reset").onclick=()=>{
  $("q").value=$("category").value=$("priority").value="";
  refilter();
};
function refilter(nextOffset=0){
  offset=nextOffset;
  if(page==="alerts"){
    closeDetail(true);
    lastRows=null;
    $("rows").replaceChildren();
    $("pager").hidden=$("empty").hidden=true;
  }
  refresh();
}
for(const id of ["category","priority","period"])$(id).onchange=()=>refilter();
$("q").oninput=()=>{
  stopReads();
  typing=setTimeout(refilter,180);
};
$("prev").onclick=()=>refilter(Math.max(0,offset-PAGE));
$("next").onclick=()=>refilter(offset+PAGE);
$("refresh").onclick=async()=>{
  if(demo){
    const now=Date.now(),delta=now-demo.now;
    demo.now=now;
    for(const item of demo.alerts){
      for(const k of ["received_at","timestamp"])item[k]=new Date(Date.parse(item[k])+delta).toISOString();
      if(item.review)item.review.reviewed_at=new Date(Math.min(now,Date.parse(item.review.reviewed_at)+delta)).toISOString();
    }
    for(const c of demo.cameras)c.last_seen=new Date(Date.parse(c.last_seen)+delta).toISOString();
  }
  await refresh();
  if(connected)toast(demo?"Demo snapshot refreshed":"Dashboard refreshed");
};
$("source").onclick=()=>{
  if(saving)return toast("Please wait for the decision to finish.");
  $("mode-title").textContent=demo?"Demo data":"Live data";
  $("mode-description").textContent=standalone?
    "This preview runs offline. Changes stay in this tab and reset on reload. Use the installed dashboard to view live alerts.":
    demo?"These sample alerts and camera states stay in this tab. Returning to live data clears all demo changes.":
    "You are connected to the review service. Explore sample alerts separately without changing live records.";
  $("switch-mode").hidden=standalone;
  $("switch-mode").textContent=demo?"Switch to live data":"Explore demo data";
  $("reset-demo").hidden=!demo;
  $("mode-box").showModal();
};
$("switch-mode").onclick=()=>{
  if(standalone || saving)return;
  if(demo)connect();else startDemo();
};
$("reset-demo").onclick=()=>{startDemo();toast("Demo data reset")};
$("profile").onclick=()=>{
  $("who").textContent=demo?"Demo reviewer":"Authorized reviewer";
  $("account-source").textContent=demo?
    "You can practice reviewing alerts here. No decisions are submitted to the server.":
    "Review an alert to confirm or dismiss it. Your decision is recorded by the review service.";
  $("logout").hidden=standalone||!signedIn;
  $("logout").textContent=demo?"End live session":"Sign out";
  $("account").showModal();
};
$("login-form").onsubmit=e=>{
  e.preventDefault();
  const key=$("key").value.trim();
  $("key").value="";
  connect({"X-API-Key":key});
};
$("demo-login").onclick=startDemo;
$("logout").onclick=async()=>{
  if(standalone || busy || saving)return;
  busy=true;
  const wasDemo=Boolean(demo);
  clearScreen();
  try{
    await api("/session",{method:"DELETE"});
    signInScreen();
  }catch(e){
    if(expired(e))signInScreen();
    else signInScreen(e.status===429?rateLimitMessage(e):"Sign-out could not be verified. Check the connection and try again.");
  }finally{
    busy=false;
    if(wasDemo && !$("login-error").textContent)startDemo();
  }
};
document.addEventListener("visibilitychange",()=>{
  if(demo || !signedIn || busy)return;
  if(document.hidden)stopReads();else refresh();
});
function init(){
  if(standalone)return startDemo();
  const params=new URLSearchParams(location.hash.slice(1));
  const ticket=params.get("ticket");
  if(ticket){
    history.replaceState(null,"",location.pathname);
    return connect({"X-Login-Ticket":ticket},params.get("demo")==="1");
  }
  if(location.hash==="#demo" || history.state?.demo)return startDemo();
  connect();
}
init();
