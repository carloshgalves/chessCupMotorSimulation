"use strict";
/* Nome, rating e relógio de cada jogador, acima e abaixo do tabuleiro. */
(() => {
  const make=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=text;
    return node;
  };
  const whole=n=>Number.isInteger(n);
  function show(target,player){
    const known=whole(player?.rating),change=player?.change;
    target.replaceChildren();target.hidden=!known;
    if(!known)return;
    target.append(make("span","player-rating-value",String(player.rating)));
    target.title="Rating atual neste ritmo";
    if(!whole(change))return;
    target.append(make("span","player-rating-change "+(change>0?"up":change<0?"down":"same"),
      change>0?"+"+change:change<0?"−"+Math.abs(change):"±0"));
    target.title="Rating antes da partida e quanto mudou com o resultado";
  }
  // Pergunta uma vez por partida, e de novo quando ela termina.
  function follow(white,black){
    let key=null,game=null,epoch=0;
    async function ask(wanted,mine,left){
      let answer=null;
      try{
        const response=await fetch("/api/competition/game-rating?"+new URLSearchParams(wanted),{cache:"no-store"});
        if(response.ok)answer=await response.json();
        else if(response.status===404||response.status===400)left=0;
      }catch(_){}
      if(mine!==epoch)return;
      if(answer){show(white,answer.white);show(black,answer.black);}
      else if(left>0)setTimeout(()=>{if(mine===epoch)ask(wanted,mine,left-1);},4000);
    }
    return function update(next){
      const wanted=next?{id:next.id||"",white:next.white||"",black:next.black||"",pace:next.pace||""}:null;
      const asked=wanted&&JSON.stringify([wanted,Boolean(next.live)]);
      if(asked===key)return;
      const same=wanted&&JSON.stringify(wanted)===game;
      key=asked;game=wanted&&JSON.stringify(wanted);epoch++;
      if(!same){show(white,null);show(black,null);}
      if(wanted)ask(wanted,epoch,5);
    };
  }
  function bar(side){
    const root=make("div","game-player"),piece=make("span","game-player-piece "+side),
      name=make("strong","game-player-name"),rating=make("span","player-rating"),
      clock=make("span","game-player-clock");
    piece.setAttribute("role","img");piece.setAttribute("aria-label",side==="white"?"Brancas":"Pretas");
    rating.hidden=true;clock.hidden=true;
    root.append(piece,name,rating,clock);
    return {root,name,rating,clock};
  }
  function mount(board){
    const inner=board.parentNode,node=inner.classList.contains("eval-stage")?inner:board;
    const stage=make("div","game-stage"),black=bar("black"),white=bar("white");
    node.parentNode.insertBefore(stage,node);
    stage.append(black.root,node,white.root);
    const ratings=follow(white.rating,black.rating);
    return {
      update(game,names){
        white.name.textContent=names?.white||"";black.name.textContent=names?.black||"";
        ratings(game);
      },
      clocks(first,second,turn){
        for(const [side,text,mine] of [[white,first,"white"],[black,second,"black"]]){
          side.clock.hidden=text==null;side.clock.textContent=text??"";
          side.clock.classList.toggle("active",turn===mine);
        }
      }
    };
  }
  window.ChessSimPlayers=Object.freeze({mount,follow});
})();
