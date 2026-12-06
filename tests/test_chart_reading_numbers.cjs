/* Visible chart readings agree with their declared scale and preserve nonzero values. */
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const folder=process.env.RESEARCHHELPER_CHART_WEB||path.join(__dirname,'../products/app/frontend');
const window={},context={window,addEventListener(){},Intl,Map};
for(const name of ['visual-catalog-data','visual-library'])vm.runInNewContext(fs.readFileSync(path.join(folder,name+'.js'),'utf8'),context);
const visuals=window.RHVisuals,plain=value=>JSON.parse(JSON.stringify(value));
const cases=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/chart-reading-numbers.json'),'utf8'));
const frozen=value=>{if(value&&typeof value==='object'){Object.values(value).forEach(frozen);Object.freeze(value)}return value};
function endpointLabel(option){
 const overlay=option.series.find(series=>series.id==='line-annotations-0');
 const shape=overlay.renderItem({coordSys:{x:40,y:25,width:265,height:150}},
  {coord:([index])=>[62+index*28,74],getWidth:()=>475,getHeight:()=>240});
 return shape.children[0]?.style.text;
}
for(const row of cases)test('shared reading '+JSON.stringify(row),()=>{
 for(const kind of ['line','lollipop','grouped_bar','ranked_bar']){
  const data=frozen({labels:['观察值'],unit:'',numberDigits:row.digits,
   ...(kind==='grouped_bar'?{series:[{name:'观察值',values:[row.value]}]}:{values:[row.value]})});
  const before=JSON.stringify(data),option=visuals.option(kind,data);
  const series=option.series[kind==='lollipop'?1:0];
  const shown=kind==='line'?endpointLabel(option):series.label.formatter({dataIndex:0,value:kind==='lollipop'?[row.value,0]:row.value});
  assert.equal(shown,row.expected,kind);assert.equal(JSON.stringify(data),before);
 }
});
test('scaled line endpoints use the same unit contract as scaled bar labels',()=>{
 for(const unit of ['元','千元','份','股'])for(const kind of ['line','multi_line','area']){
  const data=frozen({labels:['明确期间'],unit,measure:'scale',
   ...(kind==='multi_line'?{series:[{name:'原值',values:[276916580]}]}:{values:[276916580]})});
  const before=JSON.stringify(data),option=visuals.option(kind,data);
  assert.equal(option.yAxis.name,unit+'×10⁶');
  assert.equal(endpointLabel(option),'276.92');
  assert.equal(option.yAxis.axisLabel.formatter(276916580),'276.91658');
  assert.equal(JSON.stringify(data),before);
 }
});
test('ordinary endpoint labels retain their explicit unit and original values',()=>{
 const data=frozen({labels:['一','二','三'],values:[100,null,125.5],unit:'元'}),before=JSON.stringify(data);
 const option=visuals.option('line',data),series=option.series[0];
 assert.equal(endpointLabel(option),'125.5元');
 assert.deepEqual(plain(series.data),data.values);assert.equal(series.connectNulls,false);assert.equal(JSON.stringify(data),before);
});
test('an actual small nonzero tick is never labeled as zero',()=>{
 const option=visuals.option('line',{labels:['点'],values:[1e-15],unit:'%'});
 for(const value of [1e-15,-1e-15,1e-100])assert.notEqual(Number(option.yAxis.axisLabel.formatter(value)),0);
 assert.equal(option.yAxis.axisLabel.formatter(0),'0');
});
test('hover retains the raw financial observation while visible labels use the axis scale',()=>{
 const data=frozen({labels:['2026年半年度'],dateLabels:{'2026年半年度':'2026年半年度'},values:[276916580],unit:'千元'});
 const option=visuals.option('line',data);
 assert.equal(endpointLabel(option),'276.92');
 assert.equal(option.tooltip.formatter([{axisValueLabel:'2026年半年度',seriesName:'营业收入',value:276916580}]),'2026年半年度\n营业收入：276,916,580千元');
});
test('dense chronological lollipops keep the source indices, missing cells and endpoints',()=>{
 const labels=Array.from({length:32},(_,i)=>new Date(Date.UTC(2025,11,12+i)).toISOString().slice(0,10));
 const values=labels.map((_,i)=>i===7?null:i-8);
 const data=frozen({labels,values,unit:'元',focusIndex:12,compactDates:true});
 const option=visuals.option('lollipop',data,'research',{width:355,height:220});
 assert.equal(option.xAxis.type,'category');
 assert.deepEqual(plain(option.xAxis.data),labels);
 assert.deepEqual(plain(option.series[0].data),values);
 assert.deepEqual(plain(option.series[1].data.map(row=>row.value)),values.map((v,i)=>[i,v]));
 assert.equal(option.xAxis.axisLabel.formatter(labels.at(-1)),labels.at(-1));
 assert.equal(option.xAxis.axisLabel.interval(0),true);
 assert.equal(option.xAxis.axisLabel.interval(labels.length-1),true);
 assert.equal(option.series[1].label.show,false);
 assert.equal(option.tooltip.formatter([{dataIndex:8}]),labels[8]+'\n0元');
 assert.equal(visuals.option('lollipop',{...data,labels:[...labels].reverse()}).yAxis.type,'category');
 assert.equal(visuals.option('lollipop',{...data,labels:labels.map((label,i)=>i===12?'2026-02-30':label)}).yAxis.type,'category');
});

test('mechanism boxes keep dates and signed readings intact in narrow and wide reports',()=>{
 const first='2025-12-09至2025-12-10，短端下行7bp，期限利差走阔2bp';
 const nodes=[{id:'observed',name:first,kind:'observation'},
  {id:'condition',name:'会前降息预期尚未充分定价',kind:'condition'},
  {id:'effect',name:'短端领跌与期限利差走阔可能延续',kind:'hypothesis'}];
 const data=frozen({nodes,links:[{source:'observed',target:'condition'},{source:'condition',target:'effect'}],qualitative:true});
 for(const width of [310,630]){
  const option=visuals.option('evidence',data,'research',{width,height:230});
  const series=option.series.find(item=>item.id==='rh-mechanism-nodes');
  const [box,label]=series.renderItem({dataIndex:0}).children;
  for(const literal of ['2025-12-09','2025-12-10','7bp','2bp'])assert.ok(label.style.text.includes(literal));
  assert.equal(label.style.text.replaceAll('\n',''),first);
  assert.ok(label.style.text.split('\n').length*15+16<=box.shape.height);
 }
});
