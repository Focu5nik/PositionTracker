const port = process.env.GATEWAY_PORT || process.env.MONOLITH_PORT || "8000";
export const baseURL = `http://127.0.0.1:${port}`;
