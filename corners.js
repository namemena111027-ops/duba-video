// Normalized edge samples from the supplied upper-left silhouettes.
const curves = {
  pill:[[1,0],[.69,.073],[.54,.145],[.44,.218],[.36,.291],[.255,.436],[.145,.582],[.073,.727],[.018,.873],[0,1]],
  continuous:[[1,0],[.63,.023],[.47,.077],[.36,.154],[.28,.231],[.20,.308],[.135,.385],[.079,.462],[.045,.538],[.022,.692],[0,1]]
};
const sizes = new ResizeObserver(entries=>{
  for(const {target} of entries){
    const w=target.offsetWidth,h=target.offsetHeight;
    if(!w||!h)continue;
    const pill=target.matches('button,.pick,.cta,nav a');
    const r=pill?h/2:Math.min(h/2,w/2,target.matches('.hero,#player')?38:22);
    const rx=Math.min(w/2,pill?r*1.12:r),points=curves[pill?'pill':'continuous'];
    const corner=(right,bottom,reverse)=> (reverse?[...points].reverse():points).map(([x,y])=>
      (right?w-x*rx:x*rx)+'px '+(bottom?h-y*r:y*r)+'px');
    target.style.clipPath='polygon('+[...corner(false,false,true),...corner(true,false,false),
      ...corner(true,true,true),...corner(false,true,false)].join(',')+')';
    target.style.borderRadius='0';
  }
});
const selector='button,.pick,.cta,nav a,.hero,#player,section.card,article,details,form:not(.line):not(#quiz)';
function observe(node){if(node.nodeType!==1)return;if(node.matches(selector))sizes.observe(node);node.querySelectorAll(selector).forEach(el=>sizes.observe(el))}
observe(document.documentElement);
new MutationObserver(records=>{for(const r of records)r.addedNodes.forEach(observe)}).observe(document.body,{subtree:true,childList:true});
