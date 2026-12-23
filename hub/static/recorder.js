// Audio thread: pass mono blocks to the page. Nothing is played back.
class Recorder extends AudioWorkletProcessor{
  constructor(){
    super();
    this.block=new Float32Array(2048);
    this.used=0;
  }
  process([input]){
    if(!input.length)return true;
    for(let i=0;i<input[0].length;i++){
      let sum=0;
      for(const channel of input)sum+=channel[i];
      this.block[this.used++]=sum/input.length;
      if(this.used===this.block.length){
        this.port.postMessage(this.block);
        this.used=0;
      }
    }
    return true;
  }
}
registerProcessor("recorder",Recorder);
