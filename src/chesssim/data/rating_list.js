"use strict";
/* Live rating list, one for each pace. Every number comes from the local API. */
(() => {
  const $=id=>document.getElementById(id);
  const view=$("rating-view"),tab=$("tab-ratings");
  const paces=[["classical","Clássico"],["rapid","Rápido"],["blitz","Blitz"],["bullet","Bullet"]];
  const state={pace:"classical",names:new Map(),report:null,key:null,turn:0,busy:false};
  const make=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=String(text);
    return node;
  };
  const decimal=value=>Number(value).toFixed(1).replace(".",",");
  const name=slug=>state.names.get(slug)||slug;
  async function get(path){
    const response=await fetch(path,{cache:"no-store"});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||"Rating indisponível no momento");
    return data;
  }
  // Last change and highest rating of each player; the newest game comes first.
  function history(changes){
    const known=new Map();
    for(const game of changes)for(const side of ["white","black"]){
      const slug=game[side],after=Number(game[side+"_after"]);
      const other=side==="white"?"black":"white";
      if(!known.has(slug)){
        const won=game.result===(side==="white"?"1-0":"0-1");
        known.set(slug,{change:Number(game["delta_"+side]),peak:2500,
          last:(game.result==="1/2-1/2"?"Empatou com ":won?"Venceu ":"Perdeu para ")+
            name(game[other])+(side==="white"?", de brancas":", de pretas")});
      }
      const item=known.get(slug);
      item.peak=Math.max(item.peak,after,Number(game[side+"_before"]));
    }
    return known;
  }
  function paint(){
    for(const [pace] of paces){
      const button=$("rating-pace-"+pace),chosen=pace===state.pace;
      button.setAttribute("aria-pressed",String(chosen));
      button.classList.toggle("selected",chosen);
    }
    const report=state.report;
    $("rating-list").hidden=!report;
    if(!report)return;
    const rows=report.ratings.filter(r=>r.games),known=history(report.rating_changes||[]);
    const filter=$("rating-search").value.trim().toLocaleLowerCase("pt-BR");
    const shown=rows.filter(r=>name(r.slug).toLocaleLowerCase("pt-BR").includes(filter));
    $("rating-rows").replaceChildren(...shown.map(row=>{
      const tr=make("tr"),who=make("td"),open=make("button","rating-player",name(row.slug));
      open.type="button";open.title="Abrir perfil";
      open.addEventListener("click",()=>window.ChessSimHistoryNavigation?.open(row.slug));
      who.append(open);
      const item=known.get(row.slug),change=Math.round(10*(item?.change||0))/10;
      const last=make("td",change>0?"up":change<0?"down":"",
        (change>0?"+":change<0?"−":"")+decimal(Math.abs(change)));
      if(item)last.title=item.last;
      tr.append(make("td",null,row.rank+"º"),who,make("td","rating-value",decimal(row.display_rating)),
        last,make("td",null,decimal(item?.peak??row.display_rating)),
        ...[row.games,row.wins,row.draws,row.losses].map(n=>make("td",null,n)));
      return tr;
    }));
    $("rating-table").hidden=!shown.length;
    $("rating-status").textContent=!rows.length?"Nenhuma partida disputada neste ritmo ainda.":
      !shown.length?"Nenhum enxadrista corresponde à busca.":"";
    $("rating-caption").textContent=rows.length?rows.length+" enxadristas · "+
      report.counts.scored_games+(report.counts.scored_games===1?" partida":" partidas"):"";
  }
  // Reads the list again only after a game ends, in any event.
  async function refresh(){
    if(view.hidden||document.hidden||state.busy)return;
    state.busy=true;
    const turn=state.turn;
    try{
      const arena=await get("/api/arena");
      for(const p of arena.players)state.names.set(p.slug,p.name);
      const key=[state.pace,arena.finished_games,arena.solo_busy].join();
      if(key!==state.key){
        const report=await get("/api/competition/ratings?modality="+state.pace);
        if(turn===state.turn){state.report=report;state.key=key;paint();}
      }
    }catch(error){
      if(turn===state.turn&&!state.report)$("rating-status").textContent=error.message;
    }finally{state.busy=false;}
    if(turn!==state.turn)refresh();
  }
  function choose(pace){
    state.pace=pace;state.report=null;state.key=null;state.turn++;
    $("rating-status").textContent="Carregando...";$("rating-caption").textContent="";
    paint();refresh();
  }
  function hide(){view.hidden=true;tab.setAttribute("aria-pressed","false");}
  function show(){
    // Leaves every other area first; this also returns to the Arena.
    window.ChessSimHistoryNavigation?.leave();
    $("arena-view").hidden=true;$("tab-arena").setAttribute("aria-pressed","false");
    view.hidden=false;tab.setAttribute("aria-pressed","true");
    if(!state.report)choose(state.pace);else refresh();
    $("rating-heading").focus();
  }
  for(const [pace] of paces)$("rating-pace-"+pace).addEventListener("click",()=>choose(pace));
  $("rating-search").addEventListener("input",paint);
  tab.addEventListener("click",show);
  setInterval(refresh,2500);
  window.ChessSimRatingNavigation=Object.freeze({show,hide});
})();
