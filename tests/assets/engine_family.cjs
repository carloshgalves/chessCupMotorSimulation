"use strict";
/* Runs the real family selector for the page harnesses, with its own buttons. */
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,
  "../../src/chesssim/data/engine_family.js"),"utf8");
exports.install=window=>{
  const boxes={};
  const button=family=>({
    dataset:{family},attributes:{},disabled:false,textContent:"",title:"",
    names:new Set(),events:{},
    classList:{toggle(){}},
    setAttribute(key,value){this.attributes[key]=value;},
    addEventListener(event,fn){this.events[event]=fn;},
  });
  const document={getElementById(id){
    boxes[id]??={qualified:button("qualified"),calibrated:button("calibrated")};
    return {querySelectorAll:()=>Object.values(boxes[id])};
  }};
  vm.runInNewContext(source,{window,document},{filename:"engine_family.js",timeout:3000});
  return boxes;
};
