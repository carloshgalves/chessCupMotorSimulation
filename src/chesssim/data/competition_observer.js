(() => {
  "use strict";
  const make=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
  const dlg=make("dialog");dlg.className="cup-replay-dialog";
  const heading=make("h2","Assistir"), status=make("p"), select=make("select");
  select.setAttribute("aria-label","Partida");
  const bar=make("div"), board=make("div"), moves=make("ol");
  board.className="board competition-observer-board";board.setAttribute("aria-label","Tabuleiro da competição");
  const layout=make("div"), stage=make("div");layout.className="cup-replay-body";stage.append(board);
  const side=make("div");side.append(moves);layout.append(stage,side);
  moves.className="cup-replay-moves";bar.className="competition-observer-bar";
  const controls=make("div"), position=make("span"), speed=make("select");
  speed.setAttribute("aria-label","Velocidade de replay");
  for(const n of [.5,1,2,4]){const o=make("option",n+"×");o.value=n;speed.append(o);}speed.value="1";
  controls.className="cup-replay-controls competition-observer-bar";
  let base="", owner="", games=[], chosen=null, data=null, ply=0, follow=true, playing=false, watched=null, linger=0, epoch=0, busy=false, stamp=0, lastList=0, movesKey="";
  const button=(parent,label,fn)=>{const b=make("button",label);b.type="button";b.addEventListener("click",fn);parent.append(b);return b;};
  const previous=button(bar,"Partida anterior",()=>navigate(-1));
  const next=button(bar,"Próxima partida",()=>navigate(1));
  button(bar,"Ao vivo",()=>{follow=true;playing=false;chosen=null;poll();});
  bar.append(select);
  // Every game being played now, one click away.
  const lives=make("div");lives.className="competition-live-games";lives.setAttribute("aria-label","Partidas ao vivo");let livesKey="";
  const first=button(controls,"|◀",()=>seek(0)), prev=button(controls,"◀",()=>seek(ply-1));
  const forward=button(controls,"▶",()=>seek(ply+1)), end=button(controls,"▶|",()=>seek(Infinity));
  const play=button(controls,"Reproduzir",()=>{follow=false;playing=!playing;paint();});
  controls.append(position,speed);
  button(controls,"Fechar",()=>dlg.close());
  const live=window.ChessSimEval?.attach(board,{toggleHost:controls});dlg.append(heading,status,lives,bar,layout,controls);document.body.append(dlg);
  const players=window.ChessSimPlayers?.mount(board);
  const statusName={RUNNING:"Ao vivo",COMPLETED:"Concluída",PENDING:"A jogar"};
  const name=s=>s||"A definir";
  const clock=v=>v==null?"—":Math.floor(Math.max(0,v)/60)+":"+String(Math.floor(Math.max(0,v)%60)).padStart(2,"0");
  async function get(path){const r=await fetch(path,{cache:"no-store"});const j=await r.json();if(!r.ok)throw Error(j.error||"Não foi possível carregar a partida");return j;}
  function seek(n){follow=false;playing=false;ply=Math.max(0,Math.min(n,(data?.states?.length||1)-1));paint();}
  function navigate(n){const i=games.findIndex(g=>g.id===chosen);const g=games[i+n];if(g)choose(g.id);}
  function choose(id){epoch++;chosen=id;follow=games.some(g=>g.id===id&&g.status==="RUNNING");linger=0;playing=false;data=null;ply=0;paint();poll();}
  select.addEventListener("change",()=>choose(select.value));
  function paintLives(){
    const now=games.filter(g=>g.status==="RUNNING");
    const key=chosen+"|"+now.map(g=>g.id).join(" ");
    if(key===livesKey)return;
    livesKey=key;lives.hidden=now.length<2;
    lives.replaceChildren();
    for(const g of now)
      button(lives,"● "+name(g.white_name||g.white)+" × "+name(g.black_name||g.black),()=>choose(g.id))
        .setAttribute("aria-pressed",String(g.id===chosen));
  }
  function paint(){
    paintLives();
    const i=games.findIndex(g=>g.id===chosen);previous.disabled=i<=0;next.disabled=i<0||i>=games.length-1;
    select.value=chosen||"";
    const g=games[i];status.textContent=g?name(g.white_name||g.white)+" × "+name(g.black_name||g.black)+" · "+(g.result||(statusName[g.status]||"")):"Nenhuma partida disponível";
    players?.update(g&&{id:owner+g.id,white:g.white,black:g.black,pace:g.pace,live:g.status==="RUNNING"},
      g&&{white:name(g.white_name||g.white),black:name(g.black_name||g.black)});
    const states=data?.states||[];const max=states.length-1;
    if(follow)ply=Math.max(0,max);else ply=Math.min(ply,Math.max(0,max));
    const p=states[ply];
    if(p){live?.update(p.fen);window.ChessSimBoard.paint(board,{fen:p.fen,last:p.last},ply);const c=[...(p.clocks||[null,null])];if(data.status==="RUNNING"&&ply===max){const turn=p.turn==="white"?0:1;if(c[turn]!=null)c[turn]-=(data.elapsed_since_move||0)+(performance.now()-stamp)/1000;}players?.clocks(clock(c[0]),clock(c[1]),data.status==="RUNNING"&&ply===max?p.turn:null);}
    else{window.ChessSimBoard.paint(board,null);players?.clocks(null,null);}
    const key=chosen+"|"+(data?.moves||[]).map(m=>m.uci).join(" ");
    if(key!==movesKey){movesKey=key;moves.replaceChildren(...(data?.moves||[]).map((m,i)=>{const li=make("li");button(li,(i%2===0?Math.floor(i/2)+1+". ":"")+m.san,()=>seek(i+1));return li;}));}
    for(const [i,li] of Array.from(moves.children).entries())li.firstChild.setAttribute("aria-pressed",String(i+1===ply));
    position.textContent=states.length?ply+"/"+max:"—";first.disabled=prev.disabled=ply===0;forward.disabled=end.disabled=ply>=max;play.disabled=max<=0;play.textContent=playing?"Pausar replay":"Reproduzir";
  }
  async function poll(){
    if(!dlg.open||busy)return;busy=true;const e=epoch;
    try{
      if(!lastList||performance.now()-lastList>2000||!chosen){
        const list=await get(base);if(e!==epoch||!dlg.open)return;
        games=list.games.map(g=>({pace:list.pace,...g}));lastList=performance.now();
        if(watched&&list.live.includes(watched))follow=true;
        // Leave the final position on screen before moving to the next game.
        // Then prefer the same pairing, and otherwise any other live game.
        const pairing=id=>id?.split("-s")[0];
        const upcoming=list.live.includes(chosen)?chosen:
          list.live.find(id=>pairing(id)===pairing(chosen))||list.live[0];
        if(follow&&chosen&&upcoming&&upcoming!==chosen&&data?.moves?.length){
          linger=linger||performance.now()+4000;
          if(performance.now()>=linger)linger=0;
        }else linger=0;
        watched=null;
        if(follow&&!linger)chosen=upcoming||chosen||games.find(g=>g.status==="PENDING")?.id||games.at(-1)?.id;
        if(!games.some(g=>g.id===chosen))chosen=games[0]?.id||null;
        select.replaceChildren(...games.map(g=>{const o=make("option",name(g.white_name||g.white)+" × "+name(g.black_name||g.black)+" · "+(g.result||statusName[g.status]||""));o.value=g.id;return o;}));
      }
      if(chosen){const id=chosen;const current=await get(base+"/"+id);if(e!==epoch||id!==chosen||!dlg.open)return;data=current;stamp=performance.now();}
      paint();
    }catch(err){if(e===epoch&&dlg.open)status.textContent=err.message;}
    finally{busy=false;}
  }
  let lastAdvance=0;
  setInterval(()=>{if(!dlg.open)return;if(playing&&performance.now()-lastAdvance>=1000/Number(speed.value)){lastAdvance=performance.now();if(ply<(data?.states?.length||1)-1)ply++;else playing=false;paint();}},100);
  setInterval(poll,750);
  dlg.addEventListener("close",()=>{epoch++;playing=false;});
  window.CompetitionObserver={open(kind,id,gameId=null){epoch++;base="/api/"+kind+"/"+id+"/observe";owner=(kind==="cups"?"cup:":"league:")+id+":";games=[];chosen=gameId;data=null;ply=0;follow=!gameId;watched=gameId;linger=0;playing=false;lastList=0;if(!dlg.open)dlg.showModal();paint();poll();}};
})();
