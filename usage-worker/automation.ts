import {AUTOMATION_PATTERNS} from '../community-badge/traffic-policy.mjs';
// The collector leaves out the same identifiable automation as the community badge and the
// Tidbyt traffic feed: one list, community-badge/traffic-policy.mjs. Those two apply it as
// case-sensitive LIKE filters in Cloudflare's analytics; this is the same match in code, where
// % is any run of characters and _ is any one character.
//
// AUTOMATION_EXACT ('node', 'undici') is deliberately not applied here: the owner canary
// (tools/canary.mjs) is a Node client and must still receive a stored receipt.
const literal=(text:string)=>text.replace(/[.*+?^${}()|[\]\\]/g,'\\$&').replaceAll('_','.');
const MATCHERS=AUTOMATION_PATTERNS.map(pattern=>new RegExp('^'+pattern.split('%').map(literal).join('.*')+'$','s'));
/**
 * True when the client names itself a crawler, monitor or test tool. The name is only matched:
 * never persist, log or return it. A missing name is not automation.
 */
export function identifiedAutomation(userAgent:string|null):boolean {
  if(!userAgent)return false;
  // Browser names are far shorter. A longer one is matched on its first 512 characters.
  const name=userAgent.slice(0,512);
  return MATCHERS.some(matcher=>matcher.test(name));
}
