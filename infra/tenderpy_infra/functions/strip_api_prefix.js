// CloudFront viewer-request function for the /api/* behavior.
//
// The UI calls the API under /api (see ui/src/api/client.ts), as the Vite dev
// server's proxy does locally. The API's own routes have no prefix, so strip
// the leading /api segment before the request goes to the load balancer.
function handler(event) {
    var request = event.request;
    request.uri = request.uri.replace(/^\/api(?=\/|$)/, '') || '/';
    return request;
}
