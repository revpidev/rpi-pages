// /changelog-sections/* was the first home of the bilingual section fragments
// (rpi-pages 2dc3075); the fragments moved under scripts/ in c4ffe9f and the
// directory is no longer deployed, but an edge-cached copy of the first
// deployment (s-maxage=604800) could keep answering for a while. Bare 404.
export async function onRequest() {
  return new Response(null, { status: 404 });
}
