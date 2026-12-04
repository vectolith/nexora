import {Nexora} from "../src/index.js";
const af=new Nexora(process.env.NEXORA_API_KEY!);
const result=await af.provision({name:"worker-01"});
console.log(result);
