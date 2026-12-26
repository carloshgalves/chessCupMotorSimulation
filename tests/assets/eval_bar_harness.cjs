"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
class Node{
  constructor(tag){this.tag=tag;this.children=[];this.events={};this.attributes={};this.style={};
    this.hidden=false;this.textContent="";this.classes=new Set();this.parentNode=null;
    this.classList={toggle:(c,on)=>on?this.classes.add(c):this.classes.delete(c)};}
  append(...n){for(const x of n){x.parentNode=this;this.children.push(x);}}
  insertBefore(n){this.append(n);}
  setAttribute(k,v){this.attributes[k]=v;}
  addEventListener(k,f){this.events[k]=f;}
}
const store=new Map();let reply,calls=[],timers=[];
function load(){
  calls=[];timers=[];const window={};
  vm.runInContext(fs.readFileSync(process.argv[2],"utf8"),vm.createContext({window,
    document:{createElement:t=>new Node(t)},Math,String,Object,Set,encodeURIComponent,
    localStorage:{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,v)},
    setTimeout:f=>timers.push(f),clearTimeout:()=>{timers=[];},
    fetch:async url=>{calls.push(url);return {ok:true,status:200,json:async()=>reply};}}));
  const parent=new Node("div"),stage=new Node("div"),host=new Node("div");parent.append(stage);
  return {api:window.ChessSimEval,stage,host,parent};
}
const run=async()=>{const f=timers.pop();if(f)f();for(let i=0;i<6;i++)await new Promise(r=>setImmediate(r));};
(async()=>{
  reply={available:true,result:null,cp:150,mate:null,depth:20};
  let {api,stage,host,parent}=load();
  const view=api.attach(stage,{toggleHost:host});
  const bar=parent.children.at(-1).children[0],toggle=host.children[0];
  view.update("fen one");await run();
  assert.equal(calls.length,1);assert(calls[0].endsWith("fen%20one"));
  assert.equal(bar.children[1].textContent,"1,5");
  assert.match(bar.attributes["aria-label"],/Vantagem das brancas/);
  assert(parseFloat(bar.children[0].style.height)>50);
  view.update("fen one");assert.equal(timers.length,0,"same position is asked once");
  reply={available:true,result:null,cp:null,mate:-3,depth:9};
  view.update("fen two");await run();
  assert.equal(bar.children[1].textContent,"M3");
  assert.equal(bar.children[0].style.height,"0.0%");
  toggle.events.click();
  assert.equal(bar.hidden,true);assert.equal(store.get("chesssim-eval"),"0");
  const before=calls.length;view.update("fen three");await run();
  assert.equal(calls.length,before,"a hidden bar never asks for an evaluation");
  ({api,stage,host,parent}=load());
  api.attach(stage,{toggleHost:host});
  assert.equal(parent.children.at(-1).children[0].hidden,true,"the choice is remembered");
  store.clear();reply={available:false};
  ({api,stage,host,parent}=load());
  api.attach(stage,{toggleHost:host}).update("fen");await run();
  assert.equal(host.children[0].hidden,true,"without Stockfish the control disappears");
  console.log("Eval bar: PASS");
})().catch(e=>{console.error(e);process.exitCode=1;});
