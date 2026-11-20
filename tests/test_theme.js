'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('web_static/app.js','utf8').split('function setupTheme(){')[1].split('\nsetupTheme();')[0];
function fixture(saved,dark=false,broken=false){
 const select={value:'',onchange:null}, root={dataset:{}}, media={matches:dark,listener:null,addEventListener(type,fn){this.listener=fn;}};
 const store={value:saved,getItem(){if(broken)throw Error('denied');return this.value;},setItem(k,v){if(broken)throw Error('denied');this.value=v;}};
 const ctx={document:{documentElement:root},window:{matchMedia:()=>media},localStorage:store,$:()=>select};
 vm.runInNewContext('function setupTheme(){'+source+'\nsetupTheme();',ctx);
 return {select,root,media,store};
}
let f=fixture(null,true);assert.equal(f.root.dataset.theme,'dark');f.media.matches=false;f.media.listener();assert.equal(f.root.dataset.theme,'light');
f.select.value='dark';f.select.onchange();assert.equal(f.root.dataset.theme,'dark');assert.equal(f.store.value,'dark');f.media.matches=false;f.media.listener();assert.equal(f.root.dataset.theme,'dark');
f=fixture('light',true);assert.equal(f.root.dataset.theme,'light');
f=fixture(null,false,true);f.select.value='dark';f.select.onchange();assert.equal(f.root.dataset.theme,'dark');
console.log('theme tests passed');
