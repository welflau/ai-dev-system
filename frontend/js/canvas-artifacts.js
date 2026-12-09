const image=/\.(png|jpe?g|gif|webp|bmp|svg|avif|ico)$/i,video=/\.(mp4|m4v|webm|mov|ogv|mkv)$/i,audio=/\.(mp3|wav|ogg|m4a|aac|flac|opus)$/i;
export const mediaKind=p=>image.test(p)?'图片':video.test(p)?'视频':audio.test(p)?'音频':'文档与记录';
export const textFile=p=>/\.(md|markdown|txt|rst|json|ya?ml|toml|log|csv|xml|js|ts|py|css|html?)$/i.test(p);
export const safePath=p=>typeof p==='string'&&p.length>0&&!/[:\\\x00-\x1f]/.test(p)&&p.split('/').every(k=>k&&k!=='.'&&k!=='..'&&!/^(?:\.git|\.env(?:\..*)?|auth\.json)$/i.test(k));
export const fileItem=(path,tid)=>({path,tid,title:path.split('/').at(-1),media:mediaKind(path)});
export const assetItem=(asset,tid)=>({asset,tid,path:asset.path,title:asset.name||asset.path?.split('/').at(-1)||asset.id,media:mediaKind(asset.path||'')});
const rank=n=>n.media==='图片'?0:n.media==='视频'?1:n.media==='音频'?2:3;
export function gallery(items){
 const unique=new Map();
 for(const n of items){if(!n)continue;const k=n.path||n.asset?.id||n.preview||n.key;if(k)unique.set(k,n)}
 return [...unique.values()].sort((a,b)=>rank(a)-rank(b)||Number(!!b.asset)-Number(!!a.asset));
}
export const ticketPreviews=t=>gallery((t.preview_items||[]).map(a=>assetItem(a,t.id)));
