const fs=require('fs');
globalThis.window=globalThis.window||{};   // la regla lee window.ATT_CONTEO_DESDE: en el navegador existe, en Node hay que definirlo
const h=fs.readFileSync(process.argv[2],'utf8');
const i=h.indexOf('function difDias'), j=h.indexOf('function alertsHtml');
const MES=['ene','feb','mar','abr','may','jun','jul','ago','sep','oct','nov','dic'];
function iso2d(s){return new Date(s+'T00:00:00Z');}
function d2iso(d){return d.toISOString().slice(0,10);}
function addDays(s,n){var d=iso2d(s);d.setUTCDate(d.getUTCDate()+n);return d2iso(d);}
function dNum(s){return +s.slice(8,10);} function mAbbr(s){return MES[+s.slice(5,7)-1];} function fmtDay(s){return dNum(s)+' '+mAbbr(s);}
eval(h.slice(i,j)+';globalThis.alertsFor=alertsFor;globalThis.bajaProcedente=bajaProcedente;');
const sem=(lun)=>[0,1,2,3,4,5,6].map(n=>addDays(lun,n));
let ok=0,bad=0; function t(n,c){ if(c){ok++;}else{bad++;console.log('FALLA',n);} }
const mk=(o)=>({days:o});
// 4 faltas en 30 días (1,8,15,22 oct): baja
let a=alertsFor(mk({'2026-10-01':'F','2026-10-08':'FI','2026-10-15':'F','2026-10-22':'F'}),sem('2026-10-19'),'2026-10-29');
t('baja', a[0].t.startsWith('Baja procedente') && a[0].t.includes('22 oct')); 
// 3 faltas: riesgo con tope
a=alertsFor(mk({'2026-10-01':'F','2026-10-08':'FI','2026-10-15':'F'}),sem('2026-10-12'),'2026-10-18');
t('riesgo', a[0].t==='3 faltas sin justificar en 30 días · otra hasta el 30 oct y es baja', );
if(a[0].t!=='3 faltas sin justificar en 30 días · otra hasta el 30 oct y es baja') console.log(a[0].t);
// 4 faltas pero la 1.ª a 30 días de la 4.ª (1 oct y 31 oct): no baja
a=alertsFor(mk({'2026-10-01':'F','2026-10-10':'F','2026-10-20':'F','2026-10-31':'F'}),sem('2026-10-26'),'2026-11-01');
t('31 dias no es baja', !a.some(x=>x.t.startsWith('Baja')) && a[0].t.startsWith('3 faltas'));
// exactamente 29 días de diferencia sí
a=alertsFor(mk({'2026-10-01':'F','2026-10-10':'F','2026-10-20':'F','2026-10-30':'F'}),sem('2026-10-26'),'2026-11-01');
t('29 dias baja', a[0].t.startsWith('Baja procedente'));
// FJ no cuenta
a=alertsFor(mk({'2026-10-01':'F','2026-10-08':'FJ','2026-10-15':'F','2026-10-22':'F'}),sem('2026-10-19'),'2026-10-29');
t('FJ no cuenta', a[0].t.startsWith('3 faltas'));
// baja vieja (la 4.ª hace más de 30 días) no se muestra
a=alertsFor(mk({'2026-08-01':'F','2026-08-05':'F','2026-08-10':'F','2026-08-12':'F'}),sem('2026-10-19'),'2026-10-29');
t('baja vieja no sale', a.length===0);
// ventana móvil: 2 faltas viejas + 2 nuevas dentro de 30 días
a=alertsFor(mk({'2026-09-20':'F','2026-09-28':'F','2026-10-10':'F','2026-10-15':'F'}),sem('2026-10-12'),'2026-10-18');
t('movil', a[0].t.startsWith('Baja procedente') && a[0].t.includes('15 oct'));
// sin faltas
t('vacio', alertsFor(mk({}),sem('2026-10-19'),'2026-10-29').length===0);
// semana pasada: ver antes de la 4.ª
a=alertsFor(mk({'2026-10-01':'F','2026-10-08':'FI','2026-10-15':'F','2026-10-22':'F'}),sem('2026-10-12'),'2026-10-29');
t('semana previa solo riesgo', a[0].t.startsWith('3 faltas'));
console.log(ok+' ok, '+bad+' fallas'); process.exit(bad?1:0);
