document.querySelectorAll(".cmd button").forEach(function(b){b.addEventListener("click",function(){
  var c=b.parentNode.querySelector("code"),say=function(t){b.textContent=t;setTimeout(function(){b.textContent="Copy"},1800)};
  var pick=function(){getSelection().selectAllChildren(c);say("Selected")};
  if(navigator.clipboard)navigator.clipboard.writeText(c.textContent).then(function(){say("Copied")},pick);else pick();
})});
var names={vu:"VU needle gauges",led:"LED gauges",ring:"ring gauges"},shot=document.getElementById("shot"),picks=document.querySelectorAll(".pick button");
picks.forEach(function(b){b.addEventListener("click",function(){
  shot.src="assets/"+b.dataset.s+".png";shot.alt="Retro Meter with "+names[b.dataset.s];
  picks.forEach(function(p){p.setAttribute("aria-pressed",String(p===b))});
})});
