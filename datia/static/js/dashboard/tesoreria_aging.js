(function(){
let agingCache=null;
function cacheAgingData(a){agingCache=a}
function renderMultiBar(domId, titleText, labels, values, color){
  const dom=document.getElementById(domId); if(!dom||!window.echarts)return
  let chart=echarts.getInstanceByDom(dom); if(chart) chart.dispose()
  chart=echarts.init(dom,null,{renderer:'svg'})
  chart.setOption({
    title:{text:titleText,left:'center',textStyle:{fontSize:12,color:'#ddd'}},
    tooltip:{trigger:'axis'},
    legend:{data:['Importe'],bottom:0,textStyle:{color:'#bbb'}},
    grid:{left:'6%',right:'6%',bottom:'18%',top:'12%',containLabel:true},
    xAxis:{type:'category',data:labels,axisLabel:{fontSize:11}},
    yAxis:{type:'value'},
    series:[{name:'Importe',type:'bar',data:values.map(v=>Number(v||0)),itemStyle:{color},label:{show:true,position:'top',color:'#fff',fontSize:13,fontWeight:'700',backgroundColor:'rgba(0,0,0,0.55)',padding:[3,6],borderRadius:6,textShadowColor:'rgba(0,0,0,0.7)',textShadowBlur:2,formatter:(p)=>new Intl.NumberFormat('es-ES',{minimumFractionDigits:2,maximumFractionDigits:2}).format(p.value)}}]
  })
  new ResizeObserver(()=>chart.resize()).observe(dom)
}
const TRAMOS_TESORERIA=[
  ['vencido_>90','Vencido >90'],
  ['vencido_61-90','Vencido 61-90'],
  ['vencido_31-60','Vencido 31-60'],
  ['vencido_0-30','Vencido 0-30'],
  ['por_vencer_0-30','Por vencer 0-30'],
  ['por_vencer_31-60','Por vencer 31-60'],
  ['por_vencer_61-90','Por vencer 61-90'],
  ['por_vencer_>90','Por vencer >90']
]
function seriesTramo(mapa){
  const labels=[]
  const values=[]
  TRAMOS_TESORERIA.forEach(([clave,rotulo])=>{
    labels.push(rotulo)
    values.push(Number((mapa&&mapa[clave])||0))
  })
  return {labels,values}
}
function renderAgingReceivablesChart(aging){
  try{
    const serie=seriesTramo(aging&&aging.receivables)
    renderMultiBar('chart-aging-cobros','Cobros por vencimiento',serie.labels,serie.values,'#10b981')
  }catch(e){}
}
function renderAgingPayablesChart(aging){
  try{
    const serie=seriesTramo(aging&&aging.payables)
    renderMultiBar('chart-aging-pagos','Pagos por vencimiento',serie.labels,serie.values,'#ef4444')
  }catch(e){}
}
function ensureTesoreriaPolling(){
  try{
    if(window.__tesPoll)return
    window.__tesPoll=setInterval(()=>{
      const active=document.getElementById('sub-tesoreria')&&document.getElementById('sub-tesoreria').style.display!=='none'
      if(active&&typeof window.loadTesoreriaData==='function'){window.loadTesoreriaData()}
    },45000)
  }catch(e){}
}
document.addEventListener('datia:subtab-change',e=>{
  if(e.detail&&e.detail.subTabId!=='sub-tesoreria'){
    if(window.__tesPoll){clearInterval(window.__tesPoll);window.__tesPoll=null}
  }else{ensureTesoreriaPolling()}
})
window.cacheAgingData=cacheAgingData
window.renderAgingReceivablesChart=renderAgingReceivablesChart
window.renderAgingPayablesChart=renderAgingPayablesChart
window.ensureTesoreriaPolling=ensureTesoreriaPolling
})()
