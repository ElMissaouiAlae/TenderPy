// CloudFront viewer-request function for the UI (default behavior).
//
// The UI routes on the client (/tenders/42, /insights), and those paths are
// not files in the bucket. Serve index.html for any path without a file
// extension and let the app's router take over; real files (/assets/*.js,
// /index.html) are served as they are.
function handler(event) {
    var request = event.request;
    var lastSegment = request.uri.substring(request.uri.lastIndexOf('/') + 1);
    if (lastSegment.indexOf('.') === -1) {
        request.uri = '/index.html';
    }
    return request;
}
