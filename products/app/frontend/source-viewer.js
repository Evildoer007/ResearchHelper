/* Read retained originals without creating evidence, network requests or model calls. */
(() => {
  'use strict';
  const SEGMENT_SIZE = 8000;
  const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, character =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));

  function materialOf(record) {
    if (record.kind === 'filing') return record.snapshot?.material;
    if (record.kind === 'material' || Array.isArray(record.parts)) return record.snapshot || record;
    return null;
  }

  const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const exchangeEtfFields = {
    etf_daily_quotes: {etf_exchange_close:'收盘价（元/份）',etf_exchange_turnover:'成交额（元）'},
    etf_nav_history: {etf_exchange_nav:'单位净值（元/份）'},
  };
  const exchangeEtf = record => record.source==='official'&&Object.hasOwn(exchangeEtfFields,record.operation);
  const stockQuotes = record => record.source==='official'&&record.operation==='stock_daily_quotes';
  const hkexQuotes = record => record.source==='official'&&record.operation==='hkex_mainboard_day_close';
  const exchangeSnapshot = record => exchangeEtf(record)||stockQuotes(record)||hkexQuotes(record);
  const officialLpr = record => record.source==='official'&&record.operation==='lpr_history';
  const eventIndexHistory = record => record.source==='official'&&
    ['hsi_close_history','mainland_index_close_history'].includes(record.operation);
  const rawText = value => value === undefined ? '未提供' : value === null ? 'null' :
    typeof value === 'object' ? (Array.isArray(value) ? '非标量：数组，共'+value.length+'项，内容未展开' : '非标量：对象，内容未展开') : String(value);

  function officialCatalogue(container,record,version,relatedRecords) {
    const entries=record.snapshot?.entries;
    const boundary='<p class="source-boundary">目录用于定位原文，不代表证据已核验。</p>';
    if(!Array.isArray(entries)){
      container.innerHTML=boundary+'<p role="status">目录结构异常，未展示条目。请核对留存快照。</p>'+metadata(record,version);
      return;
    }
    const rows=entries.slice(0,100).filter(entry=>isObject(entry)&&typeof entry.id==='string'&&typeof entry.title==='string'&&entry.title);
    const records=Array.isArray(relatedRecords)?relatedRecords:[];
    const originalFor=entry=>{
      if(typeof record.task_id!=='string'||record.research_version!==version)return null;
      return [...records].reverse().find(item=>item.source==='official'&&item.operation==='release_original'&&item.kind==='material'&&
        item.task_id===record.task_id&&item.research_version===version&&item.parameters?.catalog_id===record.id&&
        item.parameters?.release_id===entry.id&&item.snapshot?.official_origin?.id===entry.id&&
        item.snapshot?.status==='已解析'&&typeof item.id==='string'&&item.id);
    };
    container.innerHTML=boundary+'<form class="source-search"><label for="source-catalog-query" class="sr-only">查找目录标题</label>'+
      '<input id="source-catalog-query" type="search" maxlength="80" placeholder="查找目录标题" autocomplete="off"><button type="submit">查找</button></form>'+
      '<p class="source-catalog-feedback source-location" role="status" aria-live="polite"></p>'+
      '<div class="table-wrap" tabindex="0" aria-label="留存发布目录"><table class="source-catalog"><thead><tr><th scope="col">标题</th><th scope="col">原文</th></tr></thead><tbody></tbody></table></div>'+metadata(record,version);
    const input=container.querySelector('#source-catalog-query'),body=container.querySelector('tbody'),feedback=container.querySelector('.source-catalog-feedback');
    function render(){
      const query=input.value.trim().toLocaleLowerCase(),filtered=rows.filter(entry=>entry.title.toLocaleLowerCase().includes(query));
      body.innerHTML=filtered.map(entry=>{
        const original=originalFor(entry);
        return '<tr><th scope="row">'+escapeHTML(entry.title)+'</th><td>'+(original?
          '<button type="button" class="text" data-source="'+escapeHTML(original.id)+'" data-source-task="'+escapeHTML(record.task_id)+
          '" data-source-version="'+escapeHTML(version)+'" aria-label="查看原文：'+escapeHTML(entry.title)+'">查看原文</button>':'尚未下载')+'</td></tr>';
      }).join('');
      feedback.textContent=!rows.length?'本页未留存目录条目，不代表没有相关发布。':!filtered.length?'未找到匹配标题，请调整关键词。':
        '显示'+filtered.length+'/'+rows.length+'条，目录覆盖未核验。';
      if(entries.length>100)feedback.textContent+='仅展示前100条。';
      if(rows.length!==Math.min(entries.length,100))feedback.textContent+='部分条目结构异常，未展示。';
    }
    container.querySelector('form').addEventListener('submit',event=>{event.preventDefault();render()});
    input.addEventListener('input',render);
    render();
  }

  function obtainedTime(value){
    if(typeof value!=='string'||!value)return '未记录';
    // A display conversion only: keep the exact receipt in datetime/title.
    // Date-only, unzoned and malformed legacy values remain literal.
    if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value))return escapeHTML(value);
    const date=new Date(value),calendar=new Date(value.slice(0,10)+'T00:00:00Z');
    if(!Number.isFinite(date.getTime())||!Number.isFinite(calendar.getTime())||calendar.toISOString().slice(0,10)!==value.slice(0,10))return escapeHTML(value);
    const display=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(date);
    return '<time datetime="'+escapeHTML(value)+'" title="原始获取时点：'+escapeHTML(value)+'">'+escapeHTML(display)+'，北京时间</time>';
  }

  const treasuryHistory = r => r.source==='official' && r.operation==='fed_h15_treasury_yields';
  const bankMargin = r => r.source==='official' && r.operation==='nfra_bank_statistics' && r.parameters?.stage==='table';
  function isoDay(value) {
    if(typeof value!=='string'||!/^\d{4}-\d\d-\d\d$/.test(value))return false;
    const day=new Date(value+'T00:00:00Z');
    return Number.isFinite(day.getTime())&&day.toISOString().slice(0,10)===value;
  }
  function uniqueRow(rows, predicate) {
    const i=rows.findIndex(predicate);
    return i>=0 && rows.findLastIndex(predicate)===i ? i : -1;
  }
  function observedCell(observation, code, day, value, field, unit) {
    if(!observation)return true;
    const raw=observation.raw_token??observation.raw_value;
    return (!observation.code||observation.code===code) && (!observation.period||observation.period===day) &&
      (!observation.field||observation.field===field) && (!observation.unit||observation.unit===unit) &&
      (raw==null||String(raw)===value||(/^-?\d+(?:\.\d+)?$/.test(String(raw)) &&
        String(raw).replace(/(\.\d*?[1-9])0+$|\.0+$/,'$1')===value.replace(/(\.\d*?[1-9])0+$|\.0+$/,'$1')));
  }
  function treasuryTable(record, observation) {
    const {original_text:text,url}=record.snapshot, {series,start,end}=record.parameters||{};
    if(typeof text!=='string'||text.length>750000||!Array.isArray(series)||!series.length||
       new Set(series).size!==series.length||!series.every(v=>['DGS2','DGS10'].includes(v))||
       !isoDay(start)||!isoDay(end)||start>end||
       url!=='https://fred.stlouisfed.org/graph/fredgraph.csv?'+new URLSearchParams({id:series.join(','),cosd:start,coed:end}))return null;
    const lines=text.replace(/^\uFEFF/,'').replace(/\r?\n$/,'').split(/\r?\n/);
    if(lines.shift()!==['observation_date',...series].join(','))return null;
    const rows=[];let previous='';
    for(const [index,line] of lines.entries()){
      const [day,...values]=line.split(',');
      if(!isoDay(day)||day<=previous||values.length!==series.length)return null;
      previous=day;
      if(day<start||day>end)continue;
      if(values.some(v=>!['','.'].includes(v)&&!/^[-]?\d{1,2}(?:\.\d{1,4})?$/.test(v)))return null;
      rows.push({line:index+1,day,fields:Object.fromEntries(series.map((v,i)=>[v,values[i]]))});
    }
    return {name:'美债固定期限收益率（%）',length:rows.length,row:i=>({observation_date:rows[i].day,...rows[i].fields}),
      locate:loc=>{
        const i=uniqueRow(rows,r=>r.line===loc.row), cell=rows[i];
        if(!cell||loc.kind!=='treasury_yield'||!series.includes(loc.field)||['','.'].includes(cell.fields[loc.field])||
           (loc.period!==undefined&&loc.period!==cell.day)||!observedCell(observation,loc.field,cell.day,cell.fields[loc.field],'treasury_yield','%'))return null;
        return {table:0,row:i,field:loc.field};
      }};
  }

  function bankMarginTable(record, verified, observation) {
    if(!verified||!(/^[a-f0-9]{64}$/).test(verified.original_sha256)||
       verified.original_sha256!==record.snapshot.original_sha256||!Array.isArray(verified.cells))return null;
    const rows=verified.cells, field='bank_sector_net_interest_margin';
    if(rows.some(r=>r?.field!==field||typeof r.sheet!=='string'||!Number.isInteger(r.row)||!Number.isInteger(r.column)||
       r.row<1||r.column<1||!isoDay(r.period)||r.unit!=='%'||typeof r.raw_value!=='string'||typeof r.raw_ratio!=='string'))return null;
    return {name:'商业银行净息差',length:rows.length,
      row:i=>{const r=rows[i];return {'工作表':r.sheet,'行':r.row,'列':r.column,'报告期':r.period,'单元格原值':r.raw_ratio,'净息差（%）':r.raw_value}},
      locate:loc=>{
        const i=uniqueRow(rows,r=>r.sheet===loc.sheet&&r.row===loc.row&&r.column===loc.column),r=rows[i];
        if(!r||loc.kind!==field||(loc.field!==undefined&&loc.field!==field)||loc.raw_ratio!==r.raw_ratio||
           (loc.period!==undefined&&loc.period!==r.period)||!observedCell(observation,'商业银行合计',r.period,r.raw_value,field,'%'))return null;
        return {table:0,row:i,field:'净息差（%）'};
      }};
  }

  function stockQuoteTable(record, verifiedHash, observation) {
    const snapshot=record.snapshot,code=record.parameters?.ts_code;
    if(typeof code!=='string'||!/^\d{6}\.(SH|SZ)$/.test(code)||snapshot.code!==code||
       snapshot.operation!==record.operation||!Array.isArray(snapshot.rows)||snapshot.rows.length>300||
       typeof verifiedHash!=='string'||!(/^[a-f0-9]{64}$/).test(verifiedHash)||verifiedHash!==snapshot.response_sha256)return null;
    const rows=snapshot.rows,priceLabel='收盘价（元/股）',decimal=/^-?\d+(?:\.\d+)?$/;
    if(rows.some((row,index)=>!isObject(row)||row.row!==index||!isoDay(row.day)||
       typeof row.turnover!=='string'||!decimal.test(row.turnover)||
       (row.close===null ? Number(row.turnover)!==0 : typeof row.close!=='string'||!decimal.test(row.close))))return null;
    return {name:(code.endsWith('.SH')?'上交所':'深交所')+'个股日行情',length:rows.length,
      row:i=>({'证券代码':code,'交易日':rows[i].day,[priceLabel]:rows[i].close,'成交额（元）':rows[i].turnover}),
      locate:loc=>{
        const i=rows.findIndex(r=>r.row===loc.row),r=rows[i];
        if(!r||loc.kind!=='exchange_stock_close_cell'||loc.table!==0||loc.field!=='close'||
           !(Number(r.close)>0&&Number(r.turnover)>0)||
           (loc.period!==undefined&&loc.period!==r.day)||
           !observedCell(observation,code,r.day,r.close,'close','元/股'))return null;
        return {table:0,row:i,field:priceLabel};
      }};
  }

  function hkexQuoteTable(record, verifiedHash, observation) {
    const {rows,day,original_sha256:digest}=record.snapshot;
    const {codes,currency,day:requestedDay}=record.parameters||{};
    const units={HKD:'港元',CNY:'人民币元'},unit=Object.hasOwn(units,currency)?units[currency]:null;
    const codePattern=/^(?!00000)[0-9]{5}\.HK$/;
    if(!unit||typeof verifiedHash!=='string'||!(/^[a-f0-9]{64}$/).test(verifiedHash)||verifiedHash!==digest||
       day!==requestedDay||!isoDay(day)||!Array.isArray(codes)||!codes.length||
       new Set(codes).size!==codes.length||codes.some(code=>typeof code!=='string'||!codePattern.test(code))||
       !Array.isArray(rows)||rows.length>codes.length)return null;
    const positions=new Set(),securities=new Set(),priceLabel='收盘价（'+unit+'）';
    for(const row of rows){
      if(!isObject(row)||!codes.includes(row.code)||securities.has(row.code)||
         row.date!==day||row.currency!==currency||row.table!==0||!Number.isSafeInteger(row.row)||
         row.row<1||positions.has(row.row)||typeof row.close!=='string'||
         !/^\d{1,9}(?:\.\d{1,8})?$/.test(row.close)||Number(row.close)<=0)return null;
      positions.add(row.row);securities.add(row.code);
    }
    return {name:'香港交易所主板日报',length:rows.length,
      row:i=>({'证券代码':rows[i].code,'交易日':day,'币种':currency,[priceLabel]:rows[i].close}),
      locate:loc=>{
        const i=rows.findIndex(row=>row.row===loc.row),row=rows[i];
        const observationCurrency=observation?.currency==='RMB'?'CNY':observation?.currency;
        if(!row||loc.table!==0||!['close','currency'].includes(loc.field)||
           (loc.period!==undefined&&loc.period!==day)||(observationCurrency&&observationCurrency!==currency)||
           !observedCell(observation,row.code,day,row.close,'close',unit))return null;
        return {table:0,row:i,field:loc.field==='currency'?'币种':priceLabel};
      }};
  }

  function parseQuoteJSON(text) {
    // Preserve literal decimal tokens while leaving quoted strings intact.
    return JSON.parse(text.replace(/"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
      token=>token[0]==='"'?token:JSON.stringify(token)));
  }

  function eventIndexTable(record, observation) {
    const {rows,original_text:text}=record.snapshot, p=record.parameters||{};
    if(!Array.isArray(rows))return null;
    const hk=record.operation==='hsi_close_history';
    const names={'HSTECH.HI':['02083.00','Hang Seng TECH Index'],'HSI.HI':['00001.00','Hang Seng Index']};
    let original;
    if(text!==undefined){
      if(typeof text!=='string'||text.length>300000||!isoDay(p.start)||!isoDay(p.end)||p.start>p.end)return null;
      try{
        original=parseQuoteJSON(text);
      }catch{return null}
      if(!isObject(original))return null;
      if(hk){
        if(!Array.isArray(p.codes)||!p.codes.length||!p.codes.every(code=>Object.hasOwn(names,code))||
          new Set(p.codes).size!==p.codes.length||original.code!=='0'||!Array.isArray(original.data)||
          original.data.length!==p.codes.length||new Set(original.data.map(v=>v?.indexCode)).size!==p.codes.length)return null;
        const query=new URLSearchParams({data:'valueHistoryPub',language:'en-hk',indexCodes:p.codes.map(code=>names[code][0]).join(',')});
        if(record.snapshot.url!=='https://www.hsi.com.hk/api/wsit-hsi-ddoc-ea-public-website-proxy/v1/product-data/pub/indexes/metadata/v2?'+query)return null;
      }else{
        if(!['399975.SZ','000300.SH','000001.SH'].includes(p.ts_code))return null;
        const symbol=p.ts_code.slice(0,6);
        const url=p.ts_code.endsWith('.SH')?'https://yunhq.sse.com.cn:32042/v1/sh1/dayk/'+symbol+'?select=date%2Cclose&begin=-200&end=-1':
          'https://www.szse.cn/api/market/ssjjhq/getHistoryData?marketId=1&code='+symbol+'&cycleType=32';
        if(record.snapshot.url!==url)return null;
      }
    }else if(Object.hasOwn(record.snapshot,'original_sha256'))return null;
    const positions=new Set();
    for(const r of rows){
      if(!r||!Number.isInteger(r.table)||r.table<0||!Number.isInteger(r.row)||r.row<0||!isoDay(r.date)||
        typeof r.close!=='string'||!/^\d{1,9}(?:\.\d{1,8})?$/.test(r.close)||Number(r.close)<=0)return null;
      const pos=r.table+':'+r.row;
      if(positions.has(pos))return null;
      positions.add(pos);
      if(!original)continue; // Old workspace snapshots retained only the verified rows.
      if(r.date<p.start||r.date>p.end)return null;
      if(hk){
        const series=original.data[r.table],cell=series?.valueHistory?.[r.row];
        if(!p.codes.includes(r.code)||series?.indexCode!==names[r.code][0]||
           series?.indexName!==names[r.code][1]||cell?.date!==r.date||cell?.close!==r.close)return null;
      }else{
        const sh=p.ts_code.endsWith('.SH'),data=sh?original:original.data;
        const cell=(sh?data?.kline:data?.picupdata)?.[r.row],day=cell?.[0];
        if(r.table!==0||r.code!==p.ts_code||(!sh&&original.code!=='0')||data?.code!==p.ts_code.slice(0,6)||
           !Array.isArray(cell)||cell.length!==(sh?2:9)||typeof day!=='string'||
           day.replace(/^(\d{4})(\d{2})(\d{2})$/,'$1-$2-$3')!==r.date||cell[sh?1:2]!==r.close)return null;
      }
    }
    return {name:'价格指数收盘',length:rows.length,row:i=>({'指数代码':rows[i].code,'交易日':rows[i].date,'收盘点位':rows[i].close}),
      locate:loc=>{
        const i=uniqueRow(rows,r=>r.table===loc.table&&r.row===loc.row),r=rows[i];
        if(!r||loc.field!=='close'||(loc.period!==undefined&&loc.period!==r.date)||
           !observedCell(observation,r.code,r.date,r.close,'close','点'))return null;
        return {table:0,row:i,field:'收盘点位'};
      }};
  }

  // Keep references to retained columns/rows; only the selected row becomes DOM.
  function apiTables(record, {verifiedWorkbook, verifiedStockQuote, verifiedHkexQuote, observation}) {
    const snapshot = record.snapshot;
    if (!isObject(snapshot)) return null;
    if(treasuryHistory(record)||bankMargin(record)){
      const table=treasuryHistory(record)?treasuryTable(record,observation):bankMarginTable(record,verifiedWorkbook,observation);
      return table?[table]:null;
    }
    if (record.source === 'tinyshare' || record.source==='official'&&record.operation==='etf_pcf') {
      if (!Array.isArray(snapshot.data)) return null;
      return [{name:'数据',length:snapshot.data.length,malformed:snapshot.data.some(row=>!isObject(row)),row:index => snapshot.data[index]}];
    }
    if(officialLpr(record)){
      let original;
      try{original=JSON.parse(snapshot.original_text)}catch{return null}
      const rows=original?.records,metadata=original?.data;
      if(original?.head?.rep_code!=='200'||!metadata||metadata.startDateCN!==record.parameters?.start||
         metadata.endDateCN!==record.parameters?.end||!Array.isArray(rows))return null;
      return [{name:'贷款市场报价利率',length:rows.length,malformed:rows.some(row=>!isObject(row)||typeof row.showDateCN!=='string'),
        row:index=>rows[index]}];
    }
    if(stockQuotes(record)){
      const table=stockQuoteTable(record,verifiedStockQuote,observation);
      return table?[table]:null;
    }
    if(hkexQuotes(record)){
      const table=hkexQuoteTable(record,verifiedHkexQuote,observation);
      return table?[table]:null;
    }
    if(exchangeEtf(record)){
      if(!Array.isArray(snapshot.rows)||snapshot.code!==record.parameters?.ts_code)return null;
      const daily=record.operation==='etf_daily_quotes',labels=exchangeEtfFields[record.operation];
      return [{name:daily?'ETF日行情':'ETF单位净值',length:snapshot.rows.length,
        malformed:snapshot.rows.some(row=>!isObject(row)||typeof row.day!=='string'||!Number.isInteger(row.row)),
        row:index=>{
          const row=snapshot.rows[index];
          if(!isObject(row))return null;
          return daily ? {'证券代码':snapshot.code,'交易日':row.day,
            [labels.etf_exchange_close]:row.close,[labels.etf_exchange_turnover]:row.turnover} :
            {'证券代码':snapshot.code,'估值日':row.day,[labels.etf_exchange_nav]:row.nav};
        }}];
    }
    if(eventIndexHistory(record)){
      const table=eventIndexTable(record,observation);
      return table?[table]:null;
    }
    if(record.source==='official'&&record.operation==='index_file'){
      const rows=snapshot.parsed?.members;
      if(!Array.isArray(rows))return null;
      return [{name:typeof snapshot.parsed.sheet==='string'?snapshot.parsed.sheet:'成分记录',
        length:rows.length,malformed:rows.some(row=>!isObject(row)),row:index=>rows[index]}];
    }
    if(record.source==='official'&&record.operation==='index_catalog'){
      if(!Array.isArray(snapshot.entries))return null;
      return [{name:'文件目录',length:snapshot.entries.length,malformed:snapshot.entries.some(row=>!isObject(row)),row:index=>snapshot.entries[index]}];
    }
    if (record.source !== 'ifind') return null;
    const filing = record.operation==='report_query';
    const roots = filing ? ['tables','data'].filter(key=>Object.hasOwn(snapshot,key)) : ['tables'];
    if (roots.length!==1 || !Array.isArray(snapshot[roots[0]])) return null;
    const rows=snapshot[roots[0]];
    if(filing && rows.every(value=>!isObject(value?.table)))
      return [{name:'公告目录',length:rows.length,malformed:rows.some(row=>!isObject(row)),row:index=>rows[index]}];
    const market=['cmd_history_quotation','date_sequence'].includes(record.operation);
    return rows.map((table,index) => {
      if(filing && !isObject(table?.table))
        return {name:'目录项'+(index+1),length:1,malformed:!isObject(table),row:()=>table};
      // EDB stores aligned columns directly on the table, with one series ID.
      // Market and financial APIs retain their nested column layout.
      const economic = record.operation === 'edb_service' && isObject(table) && !Object.hasOwn(table,'table');
      const columns = economic ? Object.entries(table).filter(([name])=>name!=='id') :
        isObject(table?.table) ? Object.entries(table.table) : null;
      const identifier = economic ? (Array.isArray(table.id)&&table.id.length===1 ? table.id[0] : table.id) : table?.thscode;
      const ownTime=isObject(table)&&Object.hasOwn(table,'time');
      const time=ownTime?table.time:snapshot.time;
      const dated=market&&ownTime&&Array.isArray(time);
      const singleDayQuote=dated&&time.length===1&&record.operation==='cmd_history_quotation';
      const arrays=[],unbound=[];
      for(const [name,value] of columns||[]){
        if(Array.isArray(value))arrays.push([name,value]);
        else if(singleDayQuote&&(value===null||typeof value==='string'||Number.isFinite(value)))arrays.push([name,[value]]);
        else unbound.push([name,value]);
      }
      const lengths=arrays.map(([,value])=>value.length);
      if(dated&&columns)lengths.push(time.length);
      return {name:'表' + (index + 1) + (typeof identifier === 'string' ? ' ' + identifier : ''),
        malformed:!columns || unbound.length>0 || new Set(lengths).size>1 ||
          (economic && (typeof identifier!=='string'||!Array.isArray(table.time)||!Array.isArray(table.value))),
        length:lengths.reduce((length,size)=>Math.max(length,size),0),
        unbound,
        context:position => [
          ...(economic ? [['id',identifier]] : Object.hasOwn(table,'thscode')?[['thscode',table.thscode]]:[]),
          ...(!economic&&(ownTime||Object.hasOwn(snapshot,'time'))?[['time',Array.isArray(time)?time[position]:time]]:[])],
        row:position => columns && Object.fromEntries(arrays.map(([name,values])=>[name,values[position]]))};
    });
  }

  function apiLocation(record,locator,tables){
    if(!tables)return null;
    if(tables[0]?.locate){
      if(!eventIndexHistory(record)&&locator.table!==undefined&&locator.table!==0)return null;
      return tables[0].locate(locator);
    }
    if(officialLpr(record)&&(locator.kind!=='lpr_quote'||!['1Y','5Y'].includes(locator.field)))return null;
    const single=record.source==='tinyshare'||record.source==='official';
    const position={table:single?0:locator.table,row:locator.row,field:locator.field};
    if(single&&locator.table!==undefined&&locator.table!==0)return null;
    if(locator.kind==='exchange_etf_trading_cell'&&record.source==='official'){
      if(exchangeEtf(record)){
        const fields=exchangeEtfFields[record.operation];
        if(!Object.hasOwn(fields,locator.field)||!Array.isArray(record.snapshot?.rows))return null;
        position.row=record.snapshot.rows.findIndex(row=>row?.row===locator.row);
        position.field=fields[locator.field];
      }else if(record.operation==='etf_pcf'&&locator.field==='etf_exchange_nav'){
        position.field='unit_nav';
      }else return null;
    }
    if(record.source==='official'&&record.operation==='index_file'){
      const parsed=record.snapshot?.parsed;
      if(Object.hasOwn(locator,'member')){
        if(Object.hasOwn(locator,'row')||Object.hasOwn(locator,'sheet')||Object.hasOwn(locator,'column'))return null;
        position.row=locator.member;
      }else if(Object.hasOwn(locator,'excel_row')){
        const matches=(parsed?.members||[]).map((row,index)=>row?.excel_row===locator.excel_row?index:-1).filter(index=>index>=0);
        if(matches.length!==1||Object.hasOwn(locator,'row'))return null;
        position.row=matches[0];
      }else{
        if(locator.sheet!==parsed?.sheet||!Number.isInteger(locator.row)||locator.row<1)return null;
        position.row=locator.row-1;
        const member=parsed?.members?.[position.row];
        if(locator.field!=='weight'||locator.column!==member?.weight_column||member?.excel_row!==locator.row+1)return null;
      }
    }
    if(!Number.isInteger(position.table)||position.table<0||!tables?.[position.table]||
       !Number.isInteger(position.row)||position.row<0||position.row>=tables[position.table].length)return null;
    return position;
  }

  function apiStatus(record,tables) {
    const snapshot=record.snapshot;
    if (snapshot === undefined || snapshot === null) return '未保留原始快照，不能补造原值。';
    if (!isObject(snapshot)) return '返回结构异常：快照不是已登记的对象结构。';
    if(hkexQuotes(record))return !tables?'留存日报无法核对原值。':
      tables[0].length?'收盘价已与日报核对。':'日报无所问币种的有效收盘。';
    const code=exchangeSnapshot(record)?undefined:record.source==='ifind'?snapshot.errorcode:snapshot.code;
    if ((typeof code === 'number'||typeof code === 'string') && code !== 0 && code !== '0')
      return '业务失败，具体原因待按接口定义核查。';
    const invalidLocations=record.catalog_coverage?.invalid_location_count;
    if (record.source==='ifind' && record.operation==='report_query' && record.catalog_status==='部分成功待核验'
        && Number.isInteger(invalidLocations) && invalidLocations>0 && Array.isArray(record.catalog_entries))
      return '目录保留'+record.catalog_entries.length+'条可解析记录，另有'+invalidLocations+'处结构问题。';
    if ((code !== undefined && typeof code !== 'number' && typeof code !== 'string') || !tables || tables.some(table=>table.malformed) ||
        (record.source==='tinyshare'&&snapshot.data.some(row=>!isObject(row))))
      return '返回结构异常，不能作为已核验数据。';
    if(record.status==='返回结构异常')return '响应范围或结构未通过核验，原始记录仅供核对。';
    if (!tables.some(table=>table.length)) return '接口返回为空，未保留数据行。';
    if(treasuryHistory(record))return '美联储H.15原始CSV已留存。';
    if(bankMargin(record))return '监管统计表原始单元格已核对。';
    if(officialLpr(record))return '中国货币网原始报价已留存。';
    if(exchangeSnapshot(record))return '交易所快照已留存。';
    if(eventIndexHistory(record))return '行情快照已留存。';
    return code===undefined ? '业务返回码未提供，原值待核验。' : '业务成功，原值待核验。';
  }

  function financialQueryIssues(record){
    if(record.source!=='ifind'||record.operation!=='smart_stock_picking')return '';
    const contract=record.financial_query_contract;
    if(!isObject(contract))return '<p class="source-boundary source-boundary-issues">未保留字段匹配记录，不能确认所需指标已取得。</p>';
    if(contract.query_kind==='object_discovery'){
      const unsupported=Array.isArray(contract.unsupported_candidates)?contract.unsupported_candidates:[];
      const message=typeof contract.response_issue==='string'&&contract.response_issue?contract.response_issue:
        unsupported.length?'部分候选的市场暂不支持后续查询，原值仍可浏览。':'';
      return message?'<p class="source-boundary source-boundary-issues" role="status">'+escapeHTML(message)+'</p>':'';
    }
    const messages=[];
    if(typeof contract.response_issue==='string'&&contract.response_issue)messages.push(contract.response_issue);
    else if(!Array.isArray(contract.unmatched_fields)||!Array.isArray(contract.missing_values))
      messages.push('未保留完整字段匹配记录，不能确认所需指标已取得。');
    const names=key=>Array.isArray(contract[key])?contract[key].filter(value=>typeof value==='string'&&value):[];
    const unmatched=names('unmatched_fields'),missing=names('missing_values');
    if(unmatched.length)messages.push('未匹配指标：'+unmatched.join('、')+'。不能用其他口径替代。');
    if(missing.length)messages.push('空值指标：'+missing.join('、')+'。原值保留为空，不补零。');
    return messages.length?'<p class="source-boundary source-boundary-issues" role="status">'+messages.map(escapeHTML).join(' ')+'</p>':'';
  }

  function apiFieldRow(name,value,label=name,focused=false,record=null){
    const display=record&&label===name?window.RHResearchData?.sourceFieldLabel?.(record,name):'';
    const heading=display?escapeHTML(display)+'<span class="source-field-code">'+escapeHTML(name)+'</span>':escapeHTML(label);
    return '<tr'+(focused?' class="source-field-target" aria-current="true" aria-label="证据定位字段"':'')+'><th scope="row" title="'+escapeHTML(name)+'">'+
      heading+'</th><td>'+escapeHTML(rawText(value))+'</td></tr>';
  }

  function apiFieldTable(label,rows){
    return '<div class="table-wrap" tabindex="0" aria-label="'+escapeHTML(label)+'"><table><thead><tr><th scope="col">字段</th>'+
      '<th scope="col">原值</th></tr></thead><tbody>'+rows+'</tbody></table></div>';
  }

  function apiViewer(container,record,version,locator,checks,initialTable=0) {
    const tables=apiTables(record,checks),snapshot=isObject(record.snapshot)?record.snapshot:{};
    const message=snapshot.errmsg??snapshot.msg;
    const hasMessage=message!==undefined&&message!==null&&(typeof message!=='string'||message.trim()!=='');
    let tableIndex=initialTable,rowIndex=0;
    const hasLocator=locator && Object.keys(locator).length>0;
    let invalid='';
    const position=hasLocator?apiLocation(record,locator,tables):null;
    if(hasLocator){
      if(!position)invalid='来源定位无效：表或行不存在，未跳转到其他行。';
      else{
        tableIndex=position.table;rowIndex=position.row;
        const cells=tables[tableIndex].row(rowIndex);
        if(position.field!==undefined&&(typeof position.field!=='string'||!Object.hasOwn(cells||{},position.field)||cells[position.field]===undefined))
          invalid='来源定位无效：指定字段不存在，未跳转到其他字段。';
      }
    }
    const firstReadable=tables?.findIndex(table=>table.length||table.unbound?.length)??-1;
    const boundary=record.source==='official'&&record.operation==='etf_pcf'
      ? '净值按估值日展示，清单公告日单独保留。'
      : hkexQuotes(record) ? ''
      : stockQuotes(record) ? '收市前的当日K线为盘中记录。'
      : exchangeEtf(record) ? '交易所留存值，按原交易日或估值日显示。'
      : eventIndexHistory(record) ? '按价格指数所在地的交易日显示收盘读数。'
      : record.source==='official'&&record.operation==='index_file'
      ? '成分记录保留原始权重和工作表行号，未重新归一化。'
      : record.source==='official'&&record.operation==='index_catalog'
      ? '文件目录用于定位原件，不代表历史成分或权重。'
      : record.source==='ifind'&&record.operation==='report_query'
      ? '公告目录用于定位原件，正文和首发时间须另行核对。'
      : record.source==='ifind'&&record.operation==='edb_service'
      ? '宏观原始序列。统计所属期与修订时间分别保留，不能代替首次公开时间。'
      : record.source==='ifind'&&record.operation==='data_pool'
      ? '指数原始名单。成分资格、完整性、权重及历史可得性未核验。'
      : record.source==='ifind'&&record.operation==='smart_stock_picking'&&record.financial_query_contract?.query_kind==='object_discovery'
      ? '研究候选。行业归属和样本完整性未核验，后续需查原件。'
      : record.source==='ifind'&&record.operation==='smart_stock_picking'
      ? '财务原始记录。单位、币种、合并范围及历史版本未核验，不用于计算或投资判断。'
      : '';
    const compactHkex=hkexQuotes(record)&&tables?.[0]?.length<=1?' hidden':'';
    container.innerHTML=(boundary?'<p class="source-boundary">'+escapeHTML(boundary)+'</p>':'')+
      financialQueryIssues(record)+
      (record.source==='official'&&record.operation==='etf_pcf'?'<dl class="source-api-summary"><dt>净值所属日</dt><dd>'+escapeHTML(snapshot.exchange_origin?.valuation_date||'未记录')+'</dd><dt>清单公告日</dt><dd>'+escapeHTML(snapshot.exchange_origin?.announcement_date||'未记录')+'</dd></dl>':'')+
      '<dl class="source-api-summary"><dt>获取时间</dt><dd>'+obtainedTime(record.obtained_at)+'</dd><dt>业务状态</dt><dd>'+escapeHTML(apiStatus(record,tables))+
      '</dd>'+(hasMessage?'<dt>接口消息</dt><dd>'+escapeHTML(rawText(message))+'</dd>':'')+'</dl>'+
      (record.source==='tinyshare'&&['income','cashflow'].includes(record.operation)?'<p class="source-boundary">单位、币种及历史版本未核验；报告期不等于公告日。此处仅展示原值，不作计算。</p>':'')+
      '<p class="source-api-feedback" role="status" aria-live="polite">'+escapeHTML(invalid)+'</p>'+
      (invalid&&firstReadable>=0?'<button type="button" data-source-browse>浏览留存记录</button>':'')+
      (!invalid&&tables?.length?'<div class="source-navigation source-api-navigation"'+compactHkex+'>'+
      (tables.length>1?'<label for="source-table">表<select id="source-table" data-choice aria-label="选择原始表">'+tables.map((table,index)=>'<option value="'+index+'">'+escapeHTML(table.name)+'</option>').join('')+'</select></label>':'')+
      '<button type="button" data-source-row="previous">上一行</button><label for="source-row">行<input id="source-row" type="number" min="1" inputmode="numeric" aria-describedby="source-api-location"></label><button type="button" data-source-row="next">下一行</button></div><p id="source-api-location" class="source-location" aria-live="polite"'+compactHkex+'></p><div class="source-api-fields"></div>':'')+metadata(record,version);
    if(invalid){container.querySelector('[data-source-browse]')?.addEventListener('click',()=>apiViewer(container,record,version,{},checks,firstReadable));return;}
    if(!tables?.length)return;
    const input=container.querySelector('#source-row'),select=container.querySelector('#source-table'),feedback=container.querySelector('.source-api-feedback');
    function render(){
      const table=tables[tableIndex],cells=table.length?table.row(rowIndex):null;
      if(select)select.value=String(tableIndex);
      input.value=table.length?String(rowIndex+1):'';input.max=String(table.length);input.disabled=!table.length;input.removeAttribute('aria-invalid');
      container.querySelector('#source-api-location').textContent='表'+(tableIndex+1)+'/'+tables.length+'，'+(table.length?'行'+(rowIndex+1)+'/'+table.length:'无数据行');
      container.querySelector('[data-source-row="previous"]').disabled=rowIndex===0||!table.length;
      container.querySelector('[data-source-row="next"]').disabled=rowIndex+1>=table.length;
      const fields=container.querySelector('.source-api-fields');
      if(!table.length)fields.innerHTML='<p>当前表没有可逐行浏览的数据。</p>';
      else if(!isObject(cells))fields.innerHTML='<p>返回结构异常：当前行不是字段对象。</p>';
      else{
        const metadata=table.context?.(rowIndex)||[];
        // A nested field can shadow a table-level date or code. Preserve both
        // names verbatim rather than assigning an unproven business meaning.
        const duplicateNames=new Set(metadata.map(([name])=>name).filter(name=>Object.hasOwn(cells,name)));
        const context=metadata.map(([name,value])=>apiFieldRow(name,value,duplicateNames.has(name)?'表级'+name:name,false,record));
        const rows=Object.entries(cells).map(([name,value])=>{
          const focused=position&&tableIndex===position.table&&rowIndex===position.row&&name===position.field;
          const suppliedLabel=record.source==='ifind'&&record.operation==='data_pool'?record.snapshot?.outParams?.[name]:null;
          const label=typeof suppliedLabel==='string'&&suppliedLabel.trim()?suppliedLabel:name;
          return apiFieldRow(name,value,label,focused,duplicateNames.has(name)?null:record);
        });
        fields.innerHTML=apiFieldTable('原始接口字段',context.concat(rows).join(''));
      }
      if(table.unbound?.length)fields.insertAdjacentHTML('beforeend','<details class="source-metadata source-unbound-fields"><summary>未对齐字段</summary>'+
        apiFieldTable('未对齐的原始字段',table.unbound.map(([name,value])=>apiFieldRow(name,value)).join(''))+'</details>');
    }
    container.querySelectorAll('[data-source-row]').forEach(button=>button.addEventListener('click',()=>{rowIndex+=button.dataset.sourceRow==='next'?1:-1;feedback.textContent='';render()}));
    input.addEventListener('change',()=>{const value=Number(input.value);if(!Number.isInteger(value)||value<1||value>tables[tableIndex].length){input.setAttribute('aria-invalid','true');feedback.textContent='请输入1至'+tables[tableIndex].length+'的行号。';return}rowIndex=value-1;feedback.textContent='';render()});
    select?.addEventListener('change',()=>{tableIndex=Number(select.value);rowIndex=0;feedback.textContent='';render()});
    render();
    window.RHChoice?.enhanceSelects(container);
    container.querySelector('.source-field-target')?.scrollIntoView({block:'nearest'});
  }

  function metadata(record, version) {
    const snapshot=isObject(record.snapshot)?record.snapshot:{};
    const code=exchangeSnapshot(record)?undefined:record.source==='ifind'?snapshot.errorcode:snapshot.code;
    const origin=record.retained_from_version;
    const retained=record.research_version===version&&Number.isSafeInteger(origin)&&origin>0&&origin<version;
    return '<details class="source-metadata"><summary>内容版本与指纹</summary>' +
      '<dl><dt>研究版本</dt><dd>' + escapeHTML(version) + '</dd>' +
      (retained?'<dt>沿用自研究版本</dt><dd>'+escapeHTML(origin)+'</dd>':'')+
      (code!==undefined?'<dt>业务返回码</dt><dd>'+escapeHTML(rawText(code))+'</dd>':'')+
      '<dt>内容版本</dt><dd>' + escapeHTML(record.content_version ?? '未记录') + '</dd>' +
      '<dt>内容指纹</dt><dd>' + escapeHTML(record.snapshot_hash || record.hash || '未记录') + '</dd>' +
      '<dt>请求指纹</dt><dd>'+escapeHTML(record.request_hash||'未记录')+'</dd>'+
      '<dt>请求参数</dt><dd>'+escapeHTML(record.parameters===undefined?'未记录':JSON.stringify(record.parameters))+'</dd></dl></details>';
  }

  function identitySource(record) {
    const snapshot=record.snapshot||{},params=record.parameters||{};
    const mode=params.functionpara?.mode;
    const rows=Array.isArray(snapshot.tables)?snapshot.tables:[];
    let shown=0,omitted=0;
    const entries=rows.map((row,index)=>{
      const values=row?.table?.thscode;
      if(!Array.isArray(values))return '';
      return values.map((value,position)=>{
        if(shown>=100){omitted++;return ''}
        shown++;
        return '<tr><td>'+escapeHTML(index+1)+'.'+escapeHTML(position+1)+'</td><td>'+escapeHTML(row?.[mode]??'未提供')+
          '</td><td>'+escapeHTML(typeof value==='string'?value:'非明确代码，未采用')+'</td></tr>';
      }).join('');
    }).join('');
    return '<dl><dt>查询方式</dt><dd>'+escapeHTML(mode==='secname'?'证券名称':mode==='seccode'?'证券号码':'未登记')+
      '</dd><dt>原始查询</dt><dd>'+escapeHTML(params[mode]??'未提供')+'</dd><dt>响应匹配模式</dt><dd>'+escapeHTML(
        snapshot.inputParams?.isexact===1?'精确匹配':snapshot.inputParams?.isexact===0?'模糊匹配':'未确认')+
      '</dd><dt>业务返回码</dt><dd>'+escapeHTML(typeof snapshot.errorcode==='number'||typeof snapshot.errorcode==='string'?snapshot.errorcode:'未提供')+'</dd></dl>'+
      (entries?'<div class="table-wrap" tabindex="0" aria-label="代码转换原始响应"><table><thead><tr><th>原始位置</th><th>响应查询值</th><th>证券代码原值</th></tr></thead><tbody>'+entries+'</tbody></table></div>':
       '<p>未返回已登记格式的代码行，不能补造映射。</p>')+
      (omitted?'<p>仅展示前100项，另有'+escapeHTML(omitted)+'项未展示；不代表完整审阅。</p>':'');
  }

  function calendarSource(container, record, version) {
    const contract=record.calendar_contract,snapshot=record.snapshot;
    const boundary='<p class="source-boundary">iFinD交易日历原始日期。浏览不批准金融证据，不证明个券成交或历史当时可得。</p>';
    const dates=contract?.dates,paths=contract?.column_paths;
    const column=path=>Array.isArray(path)&&path.length?path.reduce((value,key)=>
      value!==null&&typeof value==='object'&&Object.hasOwn(value,key)?value[key]:undefined,snapshot):undefined;
    const valid=contract?.version===1&&contract.raw_only===true&&contract.financial_approval===false&&
      snapshot?.errorcode===0&&Array.isArray(dates)&&dates.every(day=>typeof day==='string')&&
      Array.isArray(paths)&&paths.length>0&&paths.every(path=>{
        const raw=column(path);return Array.isArray(raw)&&raw.length===dates.length&&raw.every((day,index)=>day===dates[index]);
      })&&(dates.length>0||contract.explicit_empty===true);
    if(!valid){
      container.innerHTML=boundary+'<p role="status">日历日期与留存解析不一致或尚未识别，未补造清单。</p>'+metadata(record,version);
      return;
    }
    const exchange={SSE:'上交所',SZSE:'深交所'}[contract.exchange]||contract.exchange||'未识别市场';
    container.innerHTML=boundary+'<dl class="source-api-summary"><dt>市场</dt><dd>'+escapeHTML(exchange)+
      '</dd><dt>查询窗口</dt><dd>'+escapeHTML(record.parameters?.startdate)+'至'+escapeHTML(record.parameters?.enddate)+
      '</dd><dt>返回日期</dt><dd>'+dates.length+'项</dd></dl>'+
      (dates.length?'<div class="source-navigation"><button type="button" data-calendar-page="previous">上一页</button><p class="source-location" role="status" aria-live="polite"></p><button type="button" data-calendar-page="next">下一页</button></div>'+
      '<div class="table-wrap" tabindex="0" aria-label="交易日历原始日期"><table><thead><tr><th scope="col">原始行</th><th scope="col">日期</th></tr></thead><tbody></tbody></table></div>':
      '<p role="status">该窗口明确返回空日期清单。</p>')+metadata(record,version);
    if(!dates.length)return;
    let page=0;const pageSize=50,previous=container.querySelector('[data-calendar-page=previous]'),next=container.querySelector('[data-calendar-page=next]');
    const render=()=>{
      const start=page*pageSize,end=Math.min(start+pageSize,dates.length);
      container.querySelector('tbody').innerHTML=dates.slice(start,end).map((day,index)=>
        '<tr><th scope="row">'+(start+index+1)+'</th><td>'+escapeHTML(day)+'</td></tr>').join('');
      container.querySelector('.source-location').textContent=(start+1)+'至'+end+'项，共'+dates.length+'项';
      previous.disabled=page===0;next.disabled=end===dates.length;
    };
    previous.addEventListener('click',()=>{page--;render()});next.addEventListener('click',()=>{page++;render()});
    render();
  }

  function mount(container, {record, version, locator = {}, quote = '', relatedRecords = [], verifiedWorkbook, verifiedStockQuote, verifiedHkexQuote, observation}) {
    if(record.source==='ifind'&&record.operation==='get_trade_dates'){
      calendarSource(container,record,version);
      return;
    }
    if(record.source==='official'&&record.operation==='release_catalog'){
      officialCatalogue(container,record,version,relatedRecords);
      return;
    }
    const material = materialOf(record);
    if (!material) {
      if(record.source==='ifind'&&record.operation==='get_thscode'){
        container.innerHTML='<p class="source-boundary">代码转换原始响应，浏览不批准证据或历史可得性。</p>'+identitySource(record)+metadata(record,version);
        return;
      }
      apiViewer(container,record,version,locator,{verifiedWorkbook,verifiedStockQuote,verifiedHkexQuote,observation});
      return;
    }
    const parts = Array.isArray(material.parts) ? material.parts : [];
    if (!parts.length || !parts.some(part => typeof part.text === 'string' && part.text.trim())) {
      container.innerHTML = '<p>' + escapeHTML(material.limitation || '原件未提取到正文，不能生成摘录。') + '</p>' + metadata(record, version);
      return;
    }
    const bulletin=record.source==='official'&&record.operation==='release_original'&&locator.kind==='nbs_monthly_bulletin_cell';
    let partIndex = Math.max(0, parts.findIndex(part => part.locator === locator.part));
    let bulletinOffset;
    if(bulletin){
      const title=material.official_origin?.title||'';
      const date=title.match(/(20\d{2})年(?:1[—–－-])?(1[0-2]|[1-9])月/);
      const period=date&&date[1]+'-'+date[2].padStart(2,'0');
      const index=locator.part_index,part=parts[index];
      const chars=typeof part?.text==='string'?[...part.text]:[];
      if(!Number.isInteger(index)||index<0||part?.locator!==locator.part||typeof locator.quote!=='string'||!locator.quote||
          (observation?.period&&observation.period!==period)||(observation?.field&&observation.field!=='nbs_'+locator.field)||!Number.isInteger(locator.start)||locator.start<0||
          !Number.isInteger(locator.end)||locator.end>chars.length||chars.slice(locator.start,locator.end).join('')!==locator.quote){
        container.innerHTML='<p class="source-api-feedback">来源定位无效：所选统计字段与原文位置不一致。</p>'+metadata(record,version);
        return;
      }
      partIndex=index;quote=locator.quote;bulletinOffset=chars.slice(0,locator.start).join('').length;
    }
    let start = 0, query = '', hitPart = -1, hitOffset = -1;
    const initialOffset = bulletinOffset ?? (quote ? parts[partIndex].text.indexOf(quote) : -1);
    if (initialOffset >= 0) {
      start = Math.max(0,initialOffset - 400);
      hitPart = partIndex; hitOffset = initialOffset;
    }
    const boundary = String(material.extract_version || '').startsWith('html-')
      ? '静态HTML原文，未执行脚本。动态内容与显示状态未核验。'
      : '原件解析文本，浏览不等于已核验。图片与版面未包含在文本中。';
    const pdfLimitation=parts.some(part=>part.pdf_layout_limited||part.pdf_text_limited)&&typeof material.limitation==='string'?material.limitation:'';
    container.innerHTML = '<p class="source-boundary">' + escapeHTML(boundary+pdfLimitation) + '</p>' +
      '<form class="source-search"><label class="sr-only" for="source-query">检索原件正文</label>' +
      '<input id="source-query" type="search" maxlength="80" placeholder="检索原文" autocomplete="off">' +
      '<button type="submit">查找</button><button type="button" data-source-find="previous" disabled>上一处</button>' +
      '<button type="button" data-source-find="next" disabled>下一处</button></form>' +
      '<p id="source-search-result" class="source-search-result" role="status" aria-live="polite"></p>' +
      '<div class="source-navigation"><button type="button" data-source-page="previous">上一段</button>' +
      '<label for="source-position">位置<input id="source-position" type="number" min="1" max="' + parts.length +
      '" inputmode="numeric" aria-describedby="source-location"></label>' +
      '<button type="button" data-source-page="next">下一段</button></div>' +
      '<p id="source-location" class="source-location" aria-live="polite"></p>' +
      '<div class="source-text" tabindex="0" aria-label="原件正文"></div>' + metadata(record, version);
    const textNode = container.querySelector('.source-text');
    const locationNode = container.querySelector('#source-location');
    const resultNode = container.querySelector('#source-search-result');
    const position = container.querySelector('#source-position');
    const input = container.querySelector('#source-query');
    const textOf = index => String(parts[index].text ?? '');

    function render() {
      const text = textOf(partIndex), end = Math.min(start + SEGMENT_SIZE, text.length);
      const excerpt = text.slice(start, end);
      const localHit = partIndex === hitPart ? hitOffset - start : -1;
      const needle = query || quote;
      if (needle && localHit >= 0 && localHit < excerpt.length) {
        const markedEnd = Math.min(localHit + needle.length, excerpt.length);
        textNode.innerHTML = escapeHTML(excerpt.slice(0,localHit)) + '<mark>' +
          escapeHTML(excerpt.slice(localHit,markedEnd)) + '</mark>' + escapeHTML(excerpt.slice(markedEnd));
      } else textNode.textContent = excerpt || (parts[partIndex].pdf_text_limited
        ? '本页文字编码无法可靠读取。' : '此页或段落未提取到文字。');
      position.value = String(partIndex + 1);
      position.removeAttribute('aria-invalid');
      locationNode.textContent = parts[partIndex].locator + '，位置' + (partIndex + 1) + '/' + parts.length +
        (text.length > SEGMENT_SIZE ? '，字符' + (start + 1) + '至' + end + '/' + text.length : '');
      container.querySelector('[data-source-page="previous"]').disabled = partIndex === 0 && start === 0;
      container.querySelector('[data-source-page="next"]').disabled = partIndex === parts.length - 1 && end >= text.length;
      textNode.scrollTop = 0;
    }

    function find(direction, initial = false) {
      if (!query) return;
      const beginning = initial ? 0 : hitPart;
      for (let distance = 0; distance <= parts.length; distance++) {
        const index = (beginning + direction * distance + parts.length) % parts.length;
        const text = textOf(index);
        let from = direction === 1 ? 0 : text.length;
        if (!initial && distance === 0) from = hitOffset + direction;
        if (direction === -1 && from < 0) continue;
        const offset = direction === 1 ? text.indexOf(query, from) : text.lastIndexOf(query, from);
        if (offset < 0) continue;
        partIndex = hitPart = index;
        hitOffset = offset;
        // Place the entire match in one bounded segment, including boundary hits.
        start = Math.max(0, offset - Math.min(400, Math.floor(SEGMENT_SIZE / 2)));
        render();
        return;
      }
    }

    container.querySelector('.source-search').addEventListener('submit', event => {
      event.preventDefault();
      query = input.value.trim();
      let count = 0;
      if (query) for (let index = 0; index < parts.length; index++) {
        const text = textOf(index);
        for (let offset = text.indexOf(query); offset >= 0; offset = text.indexOf(query, offset + 1)) count++;
      }
      for (const button of container.querySelectorAll('[data-source-find]')) button.disabled = count === 0;
      resultNode.textContent = !query ? '' : count ? '共' + count + '处匹配' : '未检索到该词组，不代表原件不存在相关事实。';
      if (count) find(1,true);
      else { hitPart = hitOffset = -1; render(); }
    });
    container.querySelectorAll('[data-source-find]').forEach(button => button.addEventListener('click', () =>
      find(button.dataset.sourceFind === 'next' ? 1 : -1)));
    container.querySelectorAll('[data-source-page]').forEach(button => button.addEventListener('click', () => {
      const text = textOf(partIndex);
      if (button.dataset.sourcePage === 'next') {
        if (start + SEGMENT_SIZE < text.length) start += SEGMENT_SIZE;
        else if (partIndex + 1 < parts.length) { partIndex++; start = 0; }
      } else if (start > 0) start = Math.max(0,start - SEGMENT_SIZE);
      else if (partIndex > 0) { partIndex--; start = Math.floor(Math.max(0,textOf(partIndex).length - 1) / SEGMENT_SIZE) * SEGMENT_SIZE; }
      render();
    }));
    position.addEventListener('change', () => {
      const value = Number(position.value);
      if (!Number.isInteger(value) || value < 1 || value > parts.length) {
        position.setAttribute('aria-invalid','true');
        resultNode.textContent = '请输入1至' + parts.length + '的位置序号。';
        return;
      }
      partIndex = value - 1; start = 0; render();
    });
    render();
    input.focus({preventScroll:true});
  }
  window.RHSourceViewer = {mount};
})();
