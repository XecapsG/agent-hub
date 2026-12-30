// A size check for a cut-off preview or a change within one clause. It cannot detect a missing sentence.
// A little Chinese among English words can be a hesitation. English in Chinese speech often names a product.
const FILLER=/[\u55ef\u5443\u554a\u54e6\u5662\u5509\u8bf6]/g;
const parts=text=>{
  const bare=text.replace(FILLER,"");
  return [(bare.match(/[\u3400-\u9fff]/g)||[]).length,(bare.match(/[A-Za-z0-9][A-Za-z0-9'’.-]*/g)||[]).length];
};
export function better(old,next){
  const had=parts(old),has=parts(next),all=had[0]+had[1];
  return had.every((n,i)=>n<=[.25,.05][i]*all||has[i]>=.7*n)&&has[0]+has[1]>=.6*all;
}

// Compare the words, but write the original spelling and separators. Do not cut a version or a decimal in two.
const BREAK=/(?:\s?\b(?:and|then)\b|[\n;!?\u3001\u3002\uff0c\uff1b\uff01\uff1f\uff1a]|[.,:](?!\d)|\u7136\u540e|\u8fd8\u6709)+\s*|$/gi;
const NUMBER=/(?:[-+\u2212\u8d1f]\s*)?(?:(?:\d+(?:[.,:]\d+)*|\.\d+)(?:\s*%)?|[\u3007\u96f6\u4e00\u4e8c\u4e24\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u767e\u5343\u4e07\u4ebf]+)|\b(?:minus|negative|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion)\b/g;
const NO=/[\u4e0d\u6ca1\u522b\u52ff\u672a\u65e0\u975e\u83ab\u752d\u7981\u5426]|\u62d2\u7edd|\u5173\u95ed|\b(?:not|no|off|never|nowhere|none|nothing|nobody|neither|nor|without|cannot|(?:do|does|did|ca|wo|is|are|was|were|has|have|had|could|would|should|must)nt)\b|n't\b/g;
function clauses(text){
  const out=[];
  let start=0;
  for(const {0:end,index} of text.matchAll(BREAK)){
    const body=text.slice(start,index);
    start=index+end.length;
    const words=body.normalize("NFKC").toLowerCase().replace(/’/g,"'").replace(FILLER,"").replace(/\b(?:um+|uh+|erm+)\b/g,"");
    const clean=words.replace(/([\u3400-\u9fff]{1,6})\1+/g,"$1");
    const tokens=(clean.match(/[a-z]+(?:'[a-z]+)?|\d+|[\p{L}\p{N}]/gu)||[]).filter((w,i,list)=>w!==list[i-1]);
    const key=tokens.join("");
    if(key)out.push({body,end,key,tokens,numbers:(words.match(NUMBER)||[]).map(n=>n.replace(/\s/g,"")),negations:words.match(NO)||[]});
  }
  return out;
}
function inOrder(some,all){
  let i=0;
  for(const word of all)if(word===some[i])i++;
  return i===some.length;
}
function keepsClause(a,b){
  if(!inOrder(a.numbers,b.numbers)||!inOrder(a.negations,b.negations))return false;
  if(inOrder(a.tokens,b.tokens))return true;
  // A pure cut is not a word correction.
  return !inOrder(b.tokens,a.tokens)&&better(a.body,b.body);
}
// A correction can change a word in the middle. Compare what came before and after it.
function similarity(left,right){
  const a=left.key,b=right.key;
  if(a===b)return 1;
  let i=0,j=0;
  while(a[i]===b[i])i++;
  while(i+j<Math.min(a.length,b.length)&&a.at(-1-j)===b.at(-1-j))j++;
  const score=(i+j)/Math.max(a.length,b.length);
  if(score<.5 && (inOrder(left.tokens,right.tokens)||inOrder(right.tokens,left.tokens)))return .5;
  return score;
}

// Fit the shorter list into the longer one, in order. Never invent a position for an uncertain match.
export function reread(draft,next){
  const old=clauses(draft),fresh=clauses(next);
  // The pauses may move. Accept a fuller reading when all the words are still there in order.
  const hasAll=field=>inOrder(old.flatMap(c=>c[field]),fresh.flatMap(c=>c[field]));
  if(hasAll("tokens")&&hasAll("numbers")&&hasAll("negations"))return next;
  const more=fresh.length>=old.length,[short,long]=more?[old,fresh]:[fresh,old];
  // Bound the work even if the recognizer fills a stretch with punctuation.
  const gaps=long.length-short.length;
  if(short.length*(gaps+1)>100000)return null;
  const oldKeys=new Set(old.map(c=>c.key)),newKeys=new Set(fresh.map(c=>c.key));
  const result=long.map(c=>c.body+c.end);
  let at=0,restored=!more;
  for(let i=0;i<short.length;i++){
    let best=-1,score=0;
    for(let j=at;j<=gaps+i;j++){
      const same=similarity(short[i],long[j]);
      if(same>score){best=j;score=same;}
      else if(same===score)best=-1;
      if(score===1)break;
    }
    if(best<0 || score<.5)return null;
    // A moved pause plus a correction can make two steps look like one. Do not insert either twice.
    if(score<1 && short[i].key.length>long[best].key.length){
      for(let j=Math.max(at,best-1);j<=best && j<gaps+i;j++){
        const a=long[j],b=long[j+1];
        if(similarity(short[i],{key:a.key+b.key,tokens:a.tokens.concat(b.tokens)})>=score)return null;
      }
    }
    const a=old[more?i:best],b=fresh[more?best:i];
    // Never take a different clause's exact words as a correction.
    if(a.key!==b.key && (oldKeys.has(b.key)||newKeys.has(a.key)))return null;
    if(!keepsClause(a,b)){
      result[best]=a.body+long[best].end;
      restored=true;
    }else if(!more)result[best]=b.body+a.end;
    at=best+1;
  }
  return restored?result.join(""):next;
}
