// Whether the second reading of a recording may take the place of the first one, which was put together from short pieces.
// A second reading that drops much of a language is worse. But the recognizer writes a hesitation in English speech as a Chinese sound,
// and a short piece of it now and then in Chinese words. So a little Chinese between much English may go. English words in Chinese speech are
// names and terms: they stay, unless there is hardly one.
const FILLER=/[\u55ef\u5443\u554a\u54e6\u5662\u5509\u8bf6]/g;
const parts=text=>{
  const bare=text.replace(FILLER,"");
  return [(bare.match(/[\u3400-\u9fff]/g)||[]).length,(bare.match(/[A-Za-z0-9][A-Za-z0-9'’.-]*/g)||[]).length];
};
export function better(old,next){
  const had=parts(old),has=parts(next),all=had[0]+had[1];
  return had.every((n,i)=>n<=[.25,.05][i]*all||has[i]>=.7*n)&&has[0]+has[1]>=.6*all;
}
