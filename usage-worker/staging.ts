import {createCollector} from './collector';
// Separately built staging entry; bind only the reviewed staging database.
// Access gates the bridge Worker, which deliberately strips client addresses.
export default createCollector('https://staging.maimai.party', {requireLimiter:false});
