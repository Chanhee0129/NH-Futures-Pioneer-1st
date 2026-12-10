import {handle} from '../../../lib/api.js';
export const onRequest = context => handle(context.request, context.env);
