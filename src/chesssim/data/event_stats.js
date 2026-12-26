"use strict";
/* Statistics tab shared by Copas, Ligas and Campeonatos. Every number comes from the local API. */
(() => {
  const make=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=String(text);
    return node;
  };
  const poolNames={classical:"Clássico",rapid:"Rápido",blitz:"Blitz",bullet:"Bullet"};
  const decimal=(value,digits)=>value==null?"—":Number(value).toLocaleString("pt-BR",
    {minimumFractionDigits:digits??0,maximumFractionDigits:digits??1,useGrouping:false});
  const signed=value=>value==null?"—":(value>0?"+":value<0?"−":"")+decimal(Math.abs(value),1);
  const percent=value=>value==null?"—":decimal(100*value,0)+"%";
  const ratio=([score,games])=>games?decimal(score)+"/"+games:"—";
  function duration(seconds){
    if(seconds==null)return "—";
    const total=Math.round(seconds);
    return total<60?total+" s":Math.floor(total/60)+" min "+String(total%60).padStart(2,"0")+" s";
  }
  // [key, title, explanation, value used to sort, text]; Elo columns follow the chosen pace.
  function columns(report){
    const base=[
      ["played","J","Partidas jogadas",r=>r.played],
      ["wins","V","Vitórias",r=>r.wins],
      ["draws","E","Empates",r=>r.draws],
      ["losses","D","Derrotas",r=>r.losses],
      ["share","Aprov.","Pontos conquistados por partida (vitória 1, empate ½)",r=>r.share,r=>percent(r.share)],
    ];
    const elo=report.rated?[
      ["initial","Elo inicial","Elo quando o evento começou",r=>r.elo.initial,r=>decimal(r.elo.initial,1)],
      ["current",report.finished?"Elo final":"Elo atual","Elo inicial somado às partidas deste evento",r=>r.elo.current,r=>decimal(r.elo.current,1)],
      ["change","Variação","Elo ganho ou perdido no evento",r=>r.elo.change,r=>r.elo.played?signed(r.elo.change):"—"],
      ["performance","Performance","Elo que o desempenho no evento representa",r=>r.elo.performance,r=>r.elo.performance??"—"],
      ["opponents","Adversários","Elo médio dos adversários enfrentados",r=>r.elo.opponents,r=>decimal(r.elo.opponents,1)],
    ]:[];
    return [["points","Pts","Pontos na competição",r=>r.points,r=>decimal(r.points)],
      ...elo,...base,
      ["white","Brancas","Pontos com as brancas",r=>r.white[1]?r.white[0]/r.white[1]:null,r=>ratio(r.white)],
      ["black","Pretas","Pontos com as pretas",r=>r.black[1]?r.black[0]/r.black[1]:null,r=>ratio(r.black)],
      ["unbeaten","Invicto","Maior sequência sem derrota",r=>r.unbeaten],
    ];
  }
  function create(host){
    let key="",report=null,pool=null,sort="rank",down=false,request=0,retry=0,current=null;
    const tiles=make("div","event-stats-tiles");
    const bar=make("div","event-stats-bar");
    const label=make("label",null,"Elo no ritmo");
    const select=make("select");label.append(select);
    const search=make("input");search.type="search";search.placeholder="Buscar enxadrista...";
    search.setAttribute("aria-label","Buscar enxadrista");
    bar.append(search,label);
    const scroll=make("div","event-stats-scroll");scroll.tabIndex=0;
    scroll.setAttribute("role","region");scroll.setAttribute("aria-label","Estatísticas dos enxadristas");
    const table=make("table","event-stats-table"),head=make("thead"),body=make("tbody");
    table.append(head,body);scroll.append(table);
    const foot=make("p","event-stats-note"),message=make("p","event-stats-note");
    message.setAttribute("role","status");
    host.replaceChildren(message,tiles,bar,scroll,foot);
    select.addEventListener("change",()=>{pool=select.value;paint();});
    search.addEventListener("input",()=>paint());
    function tile(title,value,detail){
      const box=make("div");
      box.append(make("span",null,title),make("strong",null,value));
      if(detail)box.append(make("small",null,detail));
      return box;
    }
    function drawTiles(elo){
      const r=report,out=[
        tile("Fase",r.stage,r.live?r.live+(r.live===1?" partida ao vivo":" partidas ao vivo"):""),
        tile(r.unit==="confrontos"?"Confrontos":"Partidas",r.done+"/"+r.total,
          r.unit==="confrontos"?r.games+" partidas jogadas":""),
      ];
      if(r.games)out.push(tile("Brancas · empates · pretas",
        ["white","draw","black"].map(k=>percent(r.results[k]/r.games)).join(" · "),
        ["white","draw","black"].map(k=>r.results[k]).join(" · ")+(r.games===1?" partida":" partidas")));
      if(r.average_seconds!=null)out.push(tile("Duração média",duration(r.average_seconds)));
      if(elo){
        const rows=r.players.map(p=>({name:p.name,...elo.players[p.slug]})).filter(p=>p.played);
        const best=(field)=>rows.reduce((a,b)=>a&&a[field]>=b[field]?a:b,null);
        const up=best("change"),top=best("performance");
        if(top)out.push(tile("Melhor performance",top.performance,top.name));
        if(up&&up.change>0)out.push(tile("Maior alta no Elo",signed(up.change),up.name));
        if(elo.upset)out.push(tile("Maior zebra",elo.upset.winner,
          "venceu "+elo.upset.loser+", com "+decimal(elo.upset.gap,1)+" de Elo a mais"));
      }
      tiles.replaceChildren(...out);
    }
    function paint(){
      if(!report)return;
      const pools=Object.keys(report.pools);
      if(!pools.includes(pool))pool=report.main_pool;
      if([...select.children].map(o=>o.value).join()!==pools.join()){
        select.replaceChildren(...pools.map(p=>{
          const o=make("option",null,poolNames[p]);o.value=p;return o;}));
      }
      select.value=pool;label.hidden=pools.length<2;
      const elo=report.pools[pool];
      drawTiles(elo);
      const list=columns(report);
      const rows=report.players.map(p=>({...p,elo:elo?.players[p.slug]}));
      const chosen=list.find(c=>c[0]===sort);
      if(!chosen)sort="rank";
      const value=chosen?chosen[3]:r=>r.rank;
      rows.sort((a,b)=>{
        const x=value(a),y=value(b);
        if(x==null||y==null)return (x==null)-(y==null)||a.rank-b.rank;
        return (down?y-x:x-y)||a.rank-b.rank;
      });
      const line=make("tr");
      const title=(id,text,hint)=>{
        const th=make("th"),button=make("button",null,text+(sort===id?down?" ▾":" ▴":""));
        button.type="button";button.title=hint;
        th.setAttribute("aria-sort",sort!==id?"none":down?"descending":"ascending");
        button.addEventListener("click",()=>{
          if(sort===id)down=!down;else{sort=id;down=id!=="rank";}
          paint();
          [...head.querySelectorAll("button")].find(b=>b.title===hint)?.focus();
        });
        th.append(button);return th;
      };
      line.append(title("rank","Pos","Posição atual na competição"),make("th",null,"Enxadrista"),
        ...list.map(c=>title(c[0],c[1],c[2])),make("th",null,"Últimas"));
      head.replaceChildren(line);
      const filter=search.value.trim().toLocaleLowerCase("pt-BR");
      const shown=rows.filter(r=>r.name.toLocaleLowerCase("pt-BR").includes(filter));
      body.replaceChildren(...shown.map(r=>{
        const tr=make("tr",r.out?"out":"");
        const who=make("td");
        who.append(make("strong",null,r.name));
        if(r.live)who.append(make("span","event-stats-live","● ao vivo"));
        if(r.situation)who.append(make("small",null,r.situation));
        tr.append(make("td",null,r.rank+"º"),who);
        for(const [id,,,raw,text] of list){
          const change=id==="change"&&r.elo.played?r.elo.change:0;
          tr.append(make("td",change>0?"up":change<0?"down":"",(text||raw)(r)));
        }
        const form=make("td","event-stats-form");
        for(const game of r.form){
          const badge=make("span","form-"+game.result,game.result);
          badge.title=({V:"Venceu ",E:"Empatou com ",D:"Perdeu para "})[game.result]+game.opponent+
            (game.side==="white"?", de brancas":", de pretas")+
            (report.knockout?" · "+(poolNames[game.pool]||"Armagedom"):"");
          badge.setAttribute("role","img");badge.setAttribute("aria-label",badge.title);
          form.append(badge);
        }
        tr.append(form);return tr;
      }));
      if(!shown.length){
        const tr=make("tr"),td=make("td",null,"Nenhum enxadrista corresponde à busca.");
        td.colSpan=list.length+3;tr.append(td);body.append(tr);
      }
      foot.textContent=[
        report.knockout?"Posição na Copa: quem segue na disputa vem antes; depois contam a rodada alcançada, o aproveitamento e as vitórias.":"",
        !report.rated?"Este evento não altera o Elo.":
          "Performance: Elo médio dos adversários ajustado pelo aproveitamento; oscila muito com poucas partidas."+
          (report.knockout?" O armagedom não conta para o Elo.":""),
      ].filter(Boolean).join(" ");
    }
    // Loads again only when something changed in the event.
    function show(kind,id,signature){
      const wanted=[kind,id,signature].join("|");
      if(wanted===key)return;
      if(current!==id){
        current=id;report=null;pool=null;sort="rank";down=false;search.value="";
        for(const part of [tiles,head,body])part.replaceChildren();
        bar.hidden=scroll.hidden=true;foot.textContent="";
        message.textContent="Carregando estatísticas...";
      }
      key=wanted;clearTimeout(retry);
      const turn=++request;
      fetch("/api/"+kind+"/"+id+"/stats",{cache:"no-store"}).then(async response=>{
        const data=await response.json();
        if(!response.ok)throw Error(data.error||"Estatísticas indisponíveis");
        if(turn!==request)return;
        report=data;message.textContent="";bar.hidden=scroll.hidden=false;paint();
      }).catch(error=>{
        if(turn!==request)return;
        message.textContent=error.message;key="";
        retry=setTimeout(()=>{if(!host.hidden)show(kind,id,signature);},4000);
      });
    }
    return {show};
  }
  const boards=new Map();
  window.EventStats=Object.freeze({
    show(host,kind,id,signature){
      if(!boards.has(host))boards.set(host,create(host));
      boards.get(host).show(kind,id,signature);
    }
  });
})();
