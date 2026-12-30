"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
class Node{
  constructor(){this.children=[];this.attributes={};this.hidden=false;this.textContent="";
    this.parentNode=null;this.classes=new Set();this.className="";
    this.classList={contains:c=>this.className.split(" ").includes(c),
      toggle:(c,on)=>on?this.classes.add(c):this.classes.delete(c)};}
  append(...n){for(const x of n){x.parentNode=this;this.children.push(x);}}
  replaceChildren(...n){this.children=[];this.append(...n);}
  insertBefore(n){this.append(n);}
  setAttribute(k,v){this.attributes[k]=v;}
}
let calls=[],answer;const window={};
vm.runInContext(fs.readFileSync(process.argv[2],"utf8"),vm.createContext({window,URLSearchParams,
  document:{createElement:()=>new Node()},setTimeout:()=>0,
  fetch:async url=>{calls.push(url);return {ok:true,status:200,json:async()=>answer};}}));
const settle=async()=>{for(let i=0;i<6;i++)await new Promise(r=>setImmediate(r));};
(async()=>{
  const parent=new Node(),board=new Node();parent.append(board);
  const view=window.ChessSimPlayers.mount(board);
  const [black,middle,white]=parent.children.at(-1).children;
  assert.equal(middle,board,"black above the board, white below");
  const game={id:"league:x:r001-g01",white:"tal",black:"fischer",pace:"3600+30",live:true};
  const names={white:"Mikhail Tal",black:"Bobby Fischer"};
  answer={white:{rating:2512,change:null},black:{rating:2590,change:null}};
  view.update(game,names);view.update({...game},names);await settle();
  assert.equal(calls.length,1,"asked once while the game goes on");
  assert.match(calls[0],/pace=3600%2B30/);
  const text=bar=>[bar.children[1].textContent,...bar.children[2].children.map(c=>c.textContent)];
  assert.deepEqual(text(white),["Mikhail Tal","2512"]);
  assert.deepEqual(text(black),["Bobby Fischer","2590"]);
  answer={white:{rating:2512,change:6},black:{rating:2590,change:-6}};
  view.update({...game,live:false},names);
  assert.deepEqual(text(white),["Mikhail Tal","2512"],"the rating stays while the new one arrives");
  await settle();
  assert.deepEqual(text(white),["Mikhail Tal","2512","+6"]);
  assert.deepEqual(text(black),["Bobby Fischer","2590","−6"]);
  view.clocks("1:00","0:59","black");
  assert.equal(white.children[3].textContent,"1:00");
  assert(black.children[3].classes.has("active")&&!white.children[3].classes.has("active"));
  view.update(null,names);
  assert.equal(white.children[2].hidden,true,"no rating for games outside the simulator");
  assert.equal(calls.length,2);
  console.log("Player bar: PASS");
})().catch(e=>{console.error(e);process.exitCode=1;});
