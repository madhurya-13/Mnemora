/** @type {import('next').NextConfig} */
const nextConfig = {
  // `next start` is unaffected; standalone output is what the production
  // container copies. It keeps the runtime image small and reproducible.
  output: "standalone",
  poweredByHeader: false,
};

export default nextConfig;
