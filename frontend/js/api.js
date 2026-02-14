/**
 * API Client – wraps fetch for authenticated requests.
 */
class APIClient {
  constructor(baseUrl = '') {
    this.baseUrl = baseUrl;
  }

  getToken() {
    return localStorage.getItem('auth_token');
  }

  setToken(token) {
    localStorage.setItem('auth_token', token);
  }

  clearToken() {
    localStorage.removeItem('auth_token');
  }

  _headers(extra = {}) {
    const h = { ...extra };
    const token = this.getToken();
    if (token) h['Authorization'] = `Bearer ${token}`;
    return h;
  }

  async _request(method, url, body, isFormData = false) {
    const opts = { method, headers: this._headers() };

    if (body) {
      if (isFormData) {
        opts.body = body; // FormData sets its own Content-Type
      } else {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
    }

    const resp = await fetch(`${this.baseUrl}${url}`, opts);

    if (resp.status === 401) {
      this.clearToken();
      window.location.href = '/login.html';
      throw new Error('Session expired');
    }

    if (resp.status === 204) return null;

    const data = await resp.json().catch(() => null);

    if (!resp.ok) {
      throw new Error(data?.detail || `Request failed (${resp.status})`);
    }

    return data;
  }

  get(url) { return this._request('GET', url); }
  post(url, body) { return this._request('POST', url, body); }
  put(url, body) { return this._request('PUT', url, body); }
  delete(url) { return this._request('DELETE', url); }

  async upload(url, file) {
    const form = new FormData();
    form.append('file', file);
    return this._request('POST', url, form, true);
  }

  downloadUrl(fileId) {
    const token = this.getToken();
    return `${this.baseUrl}/api/v1/library/files/${fileId}/download?token=${encodeURIComponent(token)}`;
  }
}
