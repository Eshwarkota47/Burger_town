import { useEffect, useState } from "react";
import { apiJson } from "../api.js";

export default function UsersModal({ open, onClose, currentUser }) {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError("");
    apiJson("/api/auth/users")
      .then((d) => setUsers(d.users || []))
      .catch((err) => setError(err.message || "Could not load users."))
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const changeRole = async (id, role) => {
    setError("");
    try {
      const data = await apiJson(`/api/auth/users/${id}/role`, {
        method: "PATCH",
        body: JSON.stringify({ role }),
      });
      setUsers((prev) => prev.map((u) => (u.id === id ? data.user : u)));
    } catch (err) {
      setError(err.message || "Role update failed.");
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="users-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <span className="section-kicker">ACCESS CONTROL</span>
            <h2 id="users-modal-title">Team accounts &amp; roles</h2>
          </div>
          <button type="button" className="btn ghost icon-btn" aria-label="Close team dialog" onClick={onClose}>×</button>
        </div>

        {error && <p role="alert" className="err">{error}</p>}
        {loading ? (
          <p className="modal-sub">Loading accounts...</p>
        ) : (
          <div className="users-table-wrap">
            <table className="users-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Role</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td>{u.name} {u.id === currentUser.id && <small>(you)</small>}</td>
                    <td>{u.email}</td>
                    <td>
                      <select
                        aria-label={`Role for ${u.email}`}
                        value={u.role}
                        disabled={u.id === currentUser.id}
                        onChange={(e) => changeRole(u.id, e.target.value)}
                      >
                        <option value="admin">admin</option>
                        <option value="analyst">analyst</option>
                        <option value="viewer">viewer</option>
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="modal-foot">
          <button type="button" className="btn ghost" onClick={onClose}>Done</button>
        </div>
      </div>
    </div>
  );
}
