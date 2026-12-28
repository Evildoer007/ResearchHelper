/* Archived dumbbells now render as grouped bars. Check real SVG positions and source values. */
import assert from 'node:assert/strict';
import path from 'node:path';
import {chromium} from './browser_runtime.mjs';
const root=path.resolve(import.meta.dirname,'..');
const browser=await chromium.launch({headless:true,channel:'chrome'}),cases=[];
try{
 const page=await browser.newPage();const errors=[];page.on('pageerror',error=>errors.push(error.message));
 await page.setContent('<div id="plot"></div>');
 for(const file of ['echarts.min.js','visual-catalog-data.js','visual-library.js'])await page.addScriptTag({path:path.join(root,'products/app/frontend',file)});
 for(const [width,height] of [[354,131],[280,160],[520,220]]){
  for(const [name,data] of Object.entries({
   indexed:{labels:['营业收入','归母净利润'],pairs:[[100,98.79399649787769],[100,95.46774518284191]],periods:['2024','2025'],unit:''},
   signed:{labels:['利润','现金流'],pairs:[[-1.25,.875],[3.4,3.4]],periods:['前期','本期'],unit:'%'},
   amount:{labels:['营业收入','经营现金流'],pairs:[[1250000000,1320000000],[400000000,350000000]],periods:['前期','本期'],unit:'元'}
  })){
   const result=await page.evaluate(({width,height,data})=>{
    const node=document.getElementById('plot');node.style.cssText='width:'+width+'px;height:'+height+'px';
    const before=JSON.stringify(data),chart=echarts.init(node,null,{renderer:'svg'});
    const legacy={scheme:'dumbbell',data};
    const adapted=RHVisuals.adapt(legacy);
    const option=RHVisuals.option(adapted.scheme,adapted.data,'research',{width,height});
    chart.setOption(option,true);
    const origin=node.getBoundingClientRect();
    const texts=[...node.querySelectorAll('svg text')].map(el=>{
     const box=el.getBoundingClientRect();
     return {text:el.textContent,x:box.left+box.width/2-origin.left,top:box.top,bottom:box.bottom};
    });
    const categories=data.labels.map(label=>texts.find(item=>item.text===label));
    const checks=data.labels.map((label,row)=>{
     const category=categories[row],axisX=chart.convertToPixel({xAxisIndex:0},row);
     const bars=option.series.map((series,period)=>{
      const seriesData=chart.getModel().getSeriesByIndex(period).getData();
      const rect=seriesData.getItemLayout(row);
      const label=seriesData.getItemGraphicEl(row).getTextContent();
      const x=rect.x+rect.width/2;
      const expected=series.label.formatter({value:series.data[row]});
      const matches=texts.filter(t=>t.text===expected&&Math.abs(t.x-x)<1.2);
      return {x,expected,matches:matches.length,hidden:label.ignore,
       clear:matches.every(t=>t.bottom<=category.top)};
     });
     return {label,aligned:Math.abs(category.x-axisX)<1.2&&bars[0].x<axisX&&bars[1].x>axisX,
      bars,hideOverlap:option.series.every(s=>s.labelLayout.hideOverlap)};
    });
    chart.dispose();
    return {checks,scheme:adapted.scheme,series:option.series.map(s=>[s.name,s.type,s.data]),
     inputUnchanged:JSON.stringify(data)===before};
   },{width,height,data});
   assert(result.inputUnchanged,name+' source data changed');
   assert.equal(result.scheme,'grouped_bar');
   assert.deepEqual(result.series,data.periods.map((period,i)=>[period,'bar',data.pairs.map(pair=>pair[i])]));
   for(const row of result.checks){
    const detail=JSON.stringify({name,width,height,...row});
    assert(row.aligned&&row.bars.every(bar=>bar.clear),detail);
    // Every label the renderer keeps must appear once over its own bar.
    assert(row.bars.some(bar=>bar.matches===1),detail);
    for(const bar of row.bars){
     if(bar.hidden)assert(row.hideOverlap,detail);
     assert.equal(bar.matches,bar.hidden?0:1,detail);
    }
   }
   cases.push({name,width,height});
  }
 }
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({status:'passed',cases:cases.length}));
}finally{await browser.close()}
