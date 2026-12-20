const test=require('node:test'),assert=require('node:assert/strict');
const A=require('../scripts/compare_analysis.js');
test('shift moves weeks and months',()=>{
 assert.equal(A.shift('2026-12-14','weekly',-52),'2025-12-15');
 assert.equal(A.shift('2026-01','monthly',-1),'2025-12');
 assert.equal(A.shift('2026-12','monthly',12),'2027-12');
});
test('axis merges sources and onAxis leaves gaps as null',()=>{
 const ax=A.axis([['2026-01','2026-03'],['2026-02','2026-03']],'2026-02');
 assert.deepEqual(ax,['2026-02','2026-03']);
 assert.deepEqual(A.onAxis(['2026-03'],[5],ax),[null,5]);
});
test('rebase uses each series first value from the range start',()=>{
 const ax=['a','b','c'];
 const r=A.rebase(ax,[null,50,75],'a');
 assert.equal(r.baseDate,'b');assert.deepEqual(r.values,[null,100,150]);
 assert.equal(A.rebase(ax,[null,null,null],'a').base,null);
});
test('rangeStart counts back whole periods',()=>{
 assert.equal(A.rangeStart(['2024-01','2026-12'],'monthly',1),'2025-12');
 assert.equal(A.rangeStart(['2024-01','2026-12'],'monthly','all'),'2024-01');
});
test('change compares the latest value with the exact earlier period and respects until',()=>{
 const ax=['2026-09','2026-10','2026-11','2026-12'],v=[100,110,121,999];
 const c=A.change(ax,v,'monthly',1,'2026-12');
 assert.equal(c.to,'2026-11');assert.ok(Math.abs(c.value-10)<1e-9);
 assert.equal(A.change(ax,v,'monthly',12).value,null);
 assert.equal(A.change(ax,[null,null,null,null],'monthly',1),null);
});
test('csv quotes cells with commas',()=>{
 assert.equal(A.csv([['a,b',1],[null,'x']]),'﻿"a,b",1\n,x');
});
test('moving averages need enough values and commonEnd finds the shared last period',()=>{
 assert.deepEqual(A.moving([1,2,3,null,5],2,2),[null,1.5,2.5,null,null]);
 assert.equal(A.commonEnd({dates:['a','b','c'],values:[1,2,3]},{dates:['a','b','c'],values:[1,2,null]}),'b');
 assert.equal(A.commonEnd({dates:['a'],values:[null]},{dates:['a'],values:[1]}),null);
});
