"use strict";
/* Barra de avaliação ao vivo. Só consulta o servidor; nunca interfere na partida. */
(() => {
  let available=null;
  const views=new Set();
  const make=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=text;
    return node;
  };
  function saved(key,fallback){
    try{const v=localStorage.getItem(key);return v===null?fallback:v==="1";}
    catch(_){return fallback;}
  }
  function save(key,on){try{localStorage.setItem(key,on?"1":"0");}catch(_){}}
  // Fração da barra para as brancas, na mesma curva usada pelo Lichess.
  function share(data){
    if(data.result)return data.result==="1-0"?1:data.result==="0-1"?0:.5;
    if(data.mate!==null)return data.mate>0?1:0;
    return 1/(1+Math.exp(-0.00368208*data.cp));
  }
  function label(data){
    if(data.result)return data.result==="1/2-1/2"?"½":data.result.replace("-","–");
    if(data.mate!==null)return "M"+Math.abs(data.mate);
    return Math.abs(data.cp/100).toFixed(1).replace(".",",");
  }
  function spoken(data){
    if(data.result)return data.result==="1/2-1/2"?"Empate":data.result==="1-0"?"Vitória das brancas":"Vitória das pretas";
    if(data.mate!==null)return "Mate em "+Math.abs(data.mate)+" para as "+(data.mate>0?"brancas":"pretas");
    if(Math.abs(data.cp)<20)return "Posição igual";
    return "Vantagem das "+(data.cp>0?"brancas":"pretas")+" de "+label(data)+" peões";
  }
  function attach(stage,{toggleHost,key="chesssim-eval",initial=true,flipped=()=>false}={}){
    const shell=make("div","eval-stage"),bar=make("div","eval-bar"),
      white=make("div","eval-white"),value=make("span","eval-value","");
    stage.parentNode.insertBefore(shell,stage);
    bar.append(white,value);shell.append(bar,stage);
    bar.setAttribute("role","img");bar.setAttribute("aria-label","Avaliação da posição");
    const toggle=make("button","eval-toggle","Avaliação");
    toggle.type="button";toggleHost.append(toggle);
    let on=saved(key,initial),fen=null,shown=null,epoch=0,timer=null;
    function sync(){
      const usable=available!==false;
      toggle.hidden=!usable;bar.hidden=!usable||!on;
      toggle.setAttribute("aria-pressed",String(on));
      toggle.title=on?"Ocultar a barra de avaliação":"Mostrar a barra de avaliação";
    }
    function draw(data){
      const part=share(data),turned=flipped();
      white.style.height=(100*part).toFixed(1)+"%";
      bar.classList.toggle("flipped",turned);
      value.textContent=label(data);
      value.classList.toggle("for-white",part>=.5);
      bar.setAttribute("aria-label",spoken(data));bar.title=spoken(data);
    }
    async function ask(){
      if(!on||available===false||!fen||fen===shown)return;
      const wanted=fen,mine=++epoch;
      try{
        const response=await fetch("/api/eval?fen="+encodeURIComponent(wanted),{cache:"no-store"});
        if(response.status===404){available=false;for(const v of views)v();return;}
        if(!response.ok)return;
        const data=await response.json();
        if(mine!==epoch)return;
        if(!data.available){available=false;for(const v of views)v();return;}
        if(data.busy){plan(300);return;}
        shown=wanted;draw(data);
      }catch(_){if(mine===epoch)plan(2000);}
    }
    function plan(wait){clearTimeout(timer);timer=setTimeout(ask,wait);}
    toggle.addEventListener("click",()=>{on=!on;save(key,on);sync();shown=null;ask();});
    views.add(sync);sync();
    return {update(next){if(!next||next===fen)return;fen=next;epoch++;plan(80);},
            redraw(){shown=null;ask();}};
  }
  window.ChessSimEval=Object.freeze({attach,share,label,spoken});
})();
