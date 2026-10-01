/**
 * Next calls this with the phase it is in. It cannot be used to tell a build from
 * a lint: in Next 14 `next lint` loads the config with PHASE_PRODUCTION_BUILD too
 * (node_modules/next/dist/cli/next-lint.js), so gating on the phase here would
 * make `npm run lint` fail for anyone without BACKEND_URL exported. The check
 * therefore lives in `rewrites()`, which only the build and dev server call.
 *
 * @type {(phase: string) => import('next').NextConfig}
 */
module.exports = () => {
  // Server-side only, so it never reaches the client bundle. Stripped of any
  // trailing slash because it is concatenated as `${BACKEND_URL}/:path*`.
  const backendUrl = (process.env.BACKEND_URL || '').replace(/\/+$/, '');

  return {
    reactStrictMode: true,
    output: 'standalone',
    experimental: {
      serverActions: { allowedOrigins: ['localhost:3000'] },
    },
    async rewrites() {
      // Local development talks to the backend directly through
      // NEXT_PUBLIC_API_BASE, so there is nothing to proxy to and no requirement.
      if (!backendUrl) {
        if (process.env.NODE_ENV === 'development') return [];
        // A production bundle without the proxy would ship the app pointing at a
        // dead /api path, so fail the build instead of deploying that. `next dev`
        // has already returned above, which keeps `npm run dev` working locally.
        throw new Error(
          'BACKEND_URL is not set (e.g. https://poliq.onrender.com, no trailing slash). ' +
            'A production build needs it to proxy /api/*; set it in the deploy environment.'
        );
      }

      // Every API call goes out through /api on this origin, so the browser sees
      // a same-site response and keeps the session cookie. Proxied rather than
      // redirected to: a rewrite keeps the request on this origin, whereas a
      // redirect would hand the browser back to the backend and reintroduce the
      // cross-site request that dropped the cookie in the first place.
      return [
        { source: '/api/:path*', destination: `${backendUrl}/:path*` },
      ];
    },
  };
};
