const $ = id => document.getElementById(id);
const sections = ["home","following","studio","review","inbox","account"];
const names = {pending:"等待審核",approved:"審核通過",changes:"要求修改",rejected:"拒絕",removed:"下架",report:"檢舉",appeal:"申訴",restore:"撤銷處置",uphold:"維持處置",resubmit:"重新送審",dismiss:"結束檢舉"};
let me = {}, catalog = [], revision = 0, previewURL;
async function api(path, body, raw=false) {
  const options = body === undefined ? {} : {method:"POST", headers:raw?{"X-Duba":"1"}:{"Content-Type":"application/json","X-Duba":"1"},body:raw?body:JSON.stringify(body)};
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "資料格式不正確，請檢查欄位。");
  return result;
}
function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
function card(item, section, tickets=[]) {
  const box=element("article","");
  const link=element("a",item.title);
  link.href="/player?id="+encodeURIComponent(item.id)+(section==="history"?"&t="+Math.floor(item.at):"");
  box.append(link,element("p",item.owner+" · "+Math.floor(item.duration)+" 秒 · "+names[item.status]+(item.visibility==="private"?" · 私人":"")));
  const actions=[];
  if(section==="public" && me.name) actions.push("report");
  if(section==="studio" && item.status==="changes") actions.push("resubmit");
  if(section==="studio" && ["rejected","removed"].includes(item.status)) actions.push("appeal");
  if(section==="review" && item.owner!==me.name){
    if(item.status==="pending") actions.push("approved","changes","rejected");
    const cases=tickets.filter(t=>t.video===item.id);
    for(const t of cases) box.append(element("p",names[t.kind]+" · "+t.reason));
    if(cases.some(t=>t.kind==="report")) actions.push("dismiss","removed");
    if(me.role==="senior" && cases.some(t=>t.kind==="appeal")) actions.push("restore","uphold");
  }
  if(["review","studio"].includes(section)){
    const history=element("details","");
    history.append(element("summary","審核紀錄"));
    history.ontoggle=async()=>{if(!history.open || history.children.length>1)return;
      try{const data=await api("/api/video/"+item.id);
        for(const row of data.history)history.append(element("p",row.stamp+" UTC · "+names[row.outcome]+" · "+row.reason));
      }catch(e){$("notice").textContent=e.message}
    };
    box.append(history);
  }
  if(actions.length){
    const form=element("form","");
    const label=element("label",actions.includes("resubmit")?"修正後標題":"理由或證據時間點");
    const reason=element("input","");reason.required=true;reason.maxLength=actions.includes("resubmit")?120:600;
    label.append(reason);form.append(label);
    for(const a of actions){const btn=element("button",names[a]);btn.value=a;form.append(btn,document.createTextNode(" "))}
    form.onsubmit=async e=>{e.preventDefault();const action=e.submitter.value;
      if(["removed","rejected"].includes(action)&&!confirm("確認"+names[action]+"這部作品？"))return;
      e.submitter.disabled=true;
      try{await api("/api/video/"+item.id+"/action",{rev:item.rev,action,reason:reason.value});await route();$("notice").textContent="案件已記錄。"}
      catch(err){$("notice").textContent=err.message}finally{e.submitter.disabled=false}
    };
    box.append(form);
  }
  return box;
}
function renderPublic(){
  const query=$("search").value.trim().toLocaleLowerCase();
  const rows=catalog.filter(v=>(v.title+" "+v.owner).toLocaleLowerCase().includes(query));
  $("publicList").replaceChildren(...rows.map(v=>card(v,"public")));
  if(!rows.length)$("publicList").append(element("p",query?"沒有符合的影片，試試其他片名。":"目前還沒有公開投稿。你可以先觀看上方的肚巴原創。"));
}
async function route(){
  const ticket=++revision;
  let section=location.hash.slice(1)||"home";
  if(!sections.includes(section))section="home";
  for(const name of sections)$(name).hidden=name!==section;
  for(const a of document.querySelectorAll("nav a")){if(a.hash==="#"+section)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")}
  $("notice").textContent="";
  if(section!=="studio")$("preview").pause();
  try{
    const account=await api("/api/me");if(ticket!==revision)return;
    me=account;
    $("reviewNav").hidden=!["senior","reviewer"].includes(me.role);
    $("auth").hidden=!!me.name;$("logout").hidden=!me.name;
    $("profile").textContent=me.name?me.name+" · 背包有 "+me.apples+" 顆蘋果":"登入後即可投稿、檢舉與查閱審核通知。";
    if(section==="home"){const rows=await api("/api/catalog/public");if(ticket===revision){catalog=rows;renderPublic()}return}
    $("shelves").hidden=!me.name;
    if(section==="account"){
      if(me.name)for(const kind of ["saved","history"]){
        const rows=await api("/api/shelf/"+kind);if(ticket!==revision)return;
        const list=$(kind+"List");list.replaceChildren(...rows.map(v=>card(v,kind)));
        if(!rows.length)list.textContent=kind==="saved"?"還沒有收藏的作品。":"尚未記錄播放進度。";
      }
      return;
    }
    if(!me.name){location.hash="account";return}
    if(section==="inbox"){const list=await api("/api/inbox");if(ticket!==revision)return;
      $("messages").replaceChildren(...list.map(n=>element("article",n.title+" · "+names[n.outcome]+"｜"+n.reason)));if(!list.length)$("messages").textContent="投稿後，你會在這裡收到審核進度。";return}
    if(section==="following"){const rows=await api("/api/shelf/following");if(ticket!==revision)return;const list=$("followingList");list.replaceChildren(...rows.map(v=>card(v,"following")));if(!rows.length)list.textContent="在作品頁關注創作者後，可以在這裡找到他們的公開影片。";return}
    const [rows,tickets]=await Promise.all([api("/api/catalog/"+section),section==="review"?api("/api/tickets"):[]]);
    if(ticket!==revision)return;
    const target=$(section+"List");target.replaceChildren(...rows.map(v=>card(v,section,tickets)));
    if(!rows.length)target.textContent="目前沒有案件。";
  }catch(e){if(ticket===revision)$("notice").textContent=e.message}
}
$("search").oninput=renderPublic;
$("auth").onsubmit=async e=>{e.preventDefault();try{await api("/api/account/"+e.submitter.value,Object.fromEntries(new FormData(e.target)));e.target.reset();location.hash="studio"}catch(err){$("notice").textContent=err.message}};
$("logout").onclick=async()=>{try{await api("/api/logout",{});$("upload").reset();clearPreview();$("studioList").replaceChildren();$("reviewList").replaceChildren();$("messages").replaceChildren();await route()}catch(e){$("notice").textContent=e.message}};
function clearPreview(){const p=$("preview");p.removeAttribute("src");p.load();p.hidden=true;if(previewURL)URL.revokeObjectURL(previewURL)}
$("upload").elements.file.onchange=e=>{clearPreview();const file=e.target.files[0];if(file){previewURL=URL.createObjectURL(file);$("preview").src=previewURL;$("preview").hidden=false}};
$("upload").onsubmit=async e=>{e.preventDefault();const f=e.target,btn=e.submitter;btn.disabled=true;
  try{const q=new URLSearchParams({title:f.elements.title.value,visibility:f.elements.visibility.value});await api("/api/upload?"+q,f.elements.file.files[0],true);clearPreview();f.reset();await route();$("notice").textContent="作品已送審，可在此查看進度。"}catch(err){$("notice").textContent=err.message}finally{btn.disabled=false}
};
window.onhashchange=route;route();
