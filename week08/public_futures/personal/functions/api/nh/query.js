import {handle} from '../../../lib/nh-query.mjs';
import {nhTransport} from '../../../lib/nh-transport.mjs';
export const onRequest=({request,env})=>handle(request,env,nhTransport);
