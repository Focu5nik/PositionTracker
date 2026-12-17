export type Company = { id: number; name: string; is_owner: boolean };

const api = "/api/v1/";

export async function ownedCompanies(): Promise<Company[] | null> {
  const response = await fetch(api + "companies", { cache: "no-store" });
  if (response.status === 403) return null;
  if (!response.ok) throw new Error();
  const companies: Company[] = await response.json();
  return companies.filter(company => company.is_owner === true);
}

async function csrfToken(response: Response): Promise<string> {
  if (!response.ok) throw new Error();
  const { csrfToken } = await response.json();
  if (typeof csrfToken !== "string" || !csrfToken) throw new Error();
  return csrfToken;
}

async function getToken() {
  return csrfToken(await fetch(api + "auth/csrf", { cache: "no-store" }));
}

export async function signIn(fields: FormData) {
  const token = await getToken();
  const response = await fetch(api + "auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": token },
    body: JSON.stringify(Object.fromEntries(fields)),
  });
  if (response.status === 403 && response.headers.get("content-type")?.includes("application/json")) {
    return null;
  }
  return csrfToken(response);
}

export async function signOut(token?: string) {
  const response = await fetch(api + "auth/logout", {
    method: "POST",
    headers: { "X-CSRFToken": token ?? await getToken() },
  });
  if (response.status !== 204) throw new Error();
}
