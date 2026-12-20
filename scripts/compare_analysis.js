(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.CompareAnalysis=api;})(globalThis,function(){
 'use strict';
 // 시세·실거래 비교 화면의 계산. 화면 그리기와 떼어 node 테스트로 검사한다.
 // 주간 시점은 월요일 날짜(YYYY-MM-DD), 월간 시점은 YYYY-MM.
 const valid=v=>typeof v==='number'&&Number.isFinite(v);
 function shift(date,kind,n){
  if(kind==='weekly'){const d=new Date(date+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+7*n);return d.toISOString().slice(0,10);}
  const [y,m]=date.split('-').map(Number),s=y*12+m-1+n;return String(Math.floor(s/12)).padStart(4,'0')+'-'+String(s%12+1).padStart(2,'0');
 }
 // 여러 출처의 시점을 합친 축. from 이전은 버린다.
 function axis(lists,from){return [...new Set(lists.flat())].filter(d=>!from||d>=from).sort();}
 // 출처 시점 → 축 시점 값. 축에 없는 시점은 null.
 function onAxis(dates,values,ax){const m=new Map();(dates||[]).forEach((d,i)=>{if(valid(values?.[i]))m.set(d,values[i]);});return ax.map(d=>m.has(d)?m.get(d):null);}
 // 범위 시작: 마지막 시점에서 n 주기 전. all이면 처음.
 function rangeStart(ax,kind,span){
  if(!ax.length||span==='all')return ax[0]||null;
  const n=kind==='weekly'?Math.round(52*span):12*span;return shift(ax[ax.length-1],kind,-n);
 }
 // 기준 시점=100으로 다시 계산. 기준은 from 이후 첫 값(출처마다 시작이 다르면 baseDate가 다르다).
 function rebase(ax,values,from){
  const i=ax.findIndex((d,j)=>d>=from&&valid(values[j]));
  if(i<0)return {base:null,baseDate:null,values:values.map(()=>null)};
  const base=values[i];
  return {base,baseDate:ax[i],values:values.map((v,j)=>j<i||!valid(v)?null:v/base*100)};
 }
 function latest(ax,values,until){
  for(let i=ax.length-1;i>=0;i--)if((!until||ax[i]<until)&&valid(values[i]))return {i,date:ax[i],value:values[i]};
  return null;
 }
 // until(미포함) 이전 마지막 값 기준 lag 주기 전 대비 변동률(%). 그 시점 값이 없으면 null.
 function change(ax,values,kind,lag,until){
  const end=latest(ax,values,until);if(!end)return null;
  const target=shift(end.date,kind,-lag),j=ax.indexOf(target);
  if(j<0||!valid(values[j])||values[j]<=0)return {value:null,from:target,to:end.date};
  return {value:(end.value/values[j]-1)*100,from:target,to:end.date};
 }
 // 직전 n개 시점 평균(값이 min개 이상일 때만). 국토부 주간 중위가격처럼 출렁이는 값을 다듬는다.
 function moving(values,n,min){return values.map((_,i)=>{const w=values.slice(Math.max(0,i-n+1),i+1).filter(valid);return valid(values[i])&&w.length>=min?w.reduce((a,b)=>a+b,0)/w.length:null;});}
 // 두 시계열의 공통 마지막 시점(둘 다 값이 있는 마지막 시점).
 function commonEnd(a,b){const set=new Set(a.dates.filter((d,i)=>valid(a.values[i])));for(let i=b.dates.length-1;i>=0;i--)if(valid(b.values[i])&&set.has(b.dates[i]))return b.dates[i];return null;}
 const LAGS={weekly:[[1,'1주'],[4,'4주'],[13,'13주'],[52,'52주']],monthly:[[1,'1개월'],[3,'3개월'],[6,'6개월'],[12,'12개월']]};
 function csv(rows){return '﻿'+rows.map(r=>r.map(v=>{const s=v==null?'':String(v);return /[",\n]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s;}).join(',')).join('\n');}
 return {valid,shift,axis,onAxis,rangeStart,rebase,latest,change,moving,commonEnd,LAGS,csv};
});
