"""Provider-specific HTTPS access. Never forward credentials to URLs supplied by responses."""

from __future__ import annotations

import ipaddress
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

import httpx


class IntegrationError(ValueError):
    def __init__(self, reason: str, status: int = 422, retry: int = 0):
        super().__init__(reason)
        self.status, self.retry = status, retry


def require(condition, reason, status=422):
    if not condition:
        raise IntegrationError(reason, status)


def https_origin(value: str) -> str:
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
    except ValueError:
        raise IntegrationError("Invalid server") from None
    require(
        url.scheme == "https"
        and host
        and url.username is None
        and not url.query
        and not url.fragment
        and url.path in ("", "/")
        and re.fullmatch(r"[a-z0-9.-]+", host),
        "Use an HTTPS server origin",
    )
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        require(host != "localhost" and not host.endswith(".localhost"), "Invalid server")
    else:
        require(not (ip.is_loopback or ip.is_link_local or ip.is_unspecified), "Invalid server")
    return "https://" + host + (f":{port}" if port and port != 443 else "")


def safe_link(value):
    try:
        url = urlsplit(str(value or ""))
        if url.scheme == "https" and url.hostname and not url.username and not url.password:
            return url._replace(query="", fragment="").geturl()
    except ValueError:
        pass
    return ""


def text(value):
    if isinstance(value, dict):
        return value.get("text") or "\n".join(text(x) for x in value.get("content", []))
    return str(value or "")[:60_000]


def retry_delay(headers):
    try:
        value = headers.get("retry-after", "")
        if value.isdigit():
            return max(1, int(value))
        if value:
            return max(1, int(parsedate_to_datetime(value).timestamp() - time.time()))
        return max(1, int(headers["x-ratelimit-reset"]) - int(time.time()))
    except (KeyError, TypeError, ValueError, OverflowError):
        return 60


def part(value):
    return quote(str(value), safe="")


def git_resource(provider, row):
    name = row["full_name" if provider == "github" else "path_with_namespace"]
    perms = row.get("permissions") or {}
    if provider == "github":
        read, write = perms.get("pull"), perms.get("push")
    else:
        access = (
            max((v or {}).get("access_level", 0) for v in perms.values() if isinstance(v, dict))
            if any(perms.values())
            else 0
        )
        read, write = (access >= 20, access >= 30) if access else (None, None)
    return {
        "id": str(row["id"]),
        "name": name,
        "url": safe_link(row.get("html_url") or row.get("web_url")),
        "branch": row.get("default_branch") or "",
        "ssh": row.get("ssh_url") or row.get("ssh_url_to_repo", ""),
        "read": read,
        "write": write,
        "fork": bool(row.get("fork") or row.get("forked_from_project")),
    }


class Tracker:
    """A short-lived, fixed-origin API client for one encrypted connection."""

    def __init__(self, account, *, transport=None):
        self.account = account
        self.provider = account["provider"]
        self.site = account["site"]
        token = account["token"]
        self.root = {
            "github": "https://api.github.com",
            "gitlab": self.site + "/api/v4",
            "linear": "https://api.linear.app",
            "jira": "https://api.atlassian.com",
        }[self.provider]
        headers = {"Authorization": "Bearer " + token}
        if self.provider == "gitlab" and account.get("auth") != "oauth":
            headers = {"PRIVATE-TOKEN": token}
        if self.provider == "linear" and token.startswith("lin_api_"):
            headers = {"Authorization": token}
        self.client = httpx.Client(
            headers=headers, timeout=15, transport=transport, trust_env=False, follow_redirects=False
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.client.close()

    def call(self, path, *, params=None, data=None, method=None):
        try:
            response = self.client.request(
                method or ("POST" if data is not None else "GET"), self.root + path, params=params, json=data
            )
        except (httpx.HTTPError, UnicodeError):
            raise IntegrationError("Provider connection unavailable", 503) from None
        code = response.status_code
        if code == 429 or (
            code == 403
            and (response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers)
        ):
            raise IntegrationError("Provider rate limit", 429, retry_delay(response.headers))
        if code in (401, 403, 404):
            raise IntegrationError("Access lost or resource unavailable. Reconnect in Settings.", code)
        if not 200 <= code < 300:
            raise IntegrationError(f"Provider rejected the request ({code})", 503 if code >= 500 else 422)
        try:
            result = response.json() if response.content else {}
        except ValueError:
            raise IntegrationError("Invalid provider response", 503) from None
        if self.provider == "linear" and result.get("errors"):
            codes = {e.get("extensions", {}).get("code") for e in result["errors"]}
            if "RATELIMITED" in codes:
                raise IntegrationError("Provider rate limit", 429, retry_delay(response.headers))
            raise IntegrationError("Linear query failed. Check permissions.", 403)
        return result, response.headers

    def get(self, path, **kwargs):
        return self.call(path, **kwargs)[0]

    def pages(self, path, key="", **params):
        for page in range(1, 1001):
            result, headers = self.call(path, params={**params, "page": page, "per_page": 100})
            rows = result[key] if key else result
            require(isinstance(rows, list), "Incomplete provider page", 503)
            yield from rows
            if "x-next-page" in headers:
                if not headers["x-next-page"]:
                    return
            elif 'rel="next"' not in headers.get("link", "") and len(rows) < 100:
                return
        raise IntegrationError("Narrow this source before retrying", 409)

    def linear(self, query, **variables):
        return self.get("/graphql", data={"query": query, "variables": variables})["data"]

    def linear_pages(self, field, query, **variables):
        cursor = None
        for _ in range(1000):
            result = self.linear(query, after=cursor, **variables)[field]
            yield from result["nodes"]
            page = result["pageInfo"]
            if not page["hasNextPage"]:
                return
            require(page["endCursor"] and page["endCursor"] != cursor, "Invalid Linear cursor", 503)
            cursor = page["endCursor"]
        raise IntegrationError("Narrow this source before retrying", 409)

    @property
    def jira(self):
        return "/ex/jira/" + part(self.account["cloud"]) + "/rest/api/3"

    def discover(self):
        p = self.provider
        if p == "github":
            if self.account.get("auth") == "installation":
                repos = self.pages("/installation/repositories", "repositories")
                identity = {
                    "id": "installation-" + self.account["installation"],
                    "login": "Installation " + self.account["installation"],
                }
            else:
                identity = self.get("/user")
                repos = self.pages("/user/repos", sort="full_name")
            return str(identity["id"]), identity["login"], [git_resource(p, r) for r in repos]
        if p == "gitlab":
            identity = self.get("/user")
            repos = self.pages("/projects", membership="true", order_by="id")
            return str(identity["id"]), identity["username"], [git_resource(p, r) for r in repos]
        if p == "linear":
            viewer = self.linear("{ viewer { id name organization { id } } }")["viewer"]
            self.account["tenant"] = viewer["organization"]["id"]
            teams = self.linear_pages(
                "teams",
                """query($after:String) {
              teams(first:100,after:$after) {nodes{id name key} pageInfo{hasNextPage endCursor}}}""",
            )
            return (
                viewer["id"],
                viewer["name"],
                [{"id": t["id"], "name": t["name"], "key": t["key"]} for t in teams],
            )
        sites = self.get("/oauth/token/accessible-resources")
        site = next(
            (s for s in sites if s["id"] == self.account.get("cloud") or s["url"].rstrip("/") == self.site), None
        )
        require(site, "Select a Jira Cloud site included in the authorization")
        self.account.update(cloud=site["id"], tenant=site["id"], site=https_origin(site["url"]))
        identity = self.get(self.jira + "/myself")
        resources = []
        for _ in range(1000):
            page = self.get(self.jira + "/project/search", params={"startAt": len(resources), "maxResults": 100})
            resources.extend({"id": str(r["id"]), "name": r["name"], "key": r["key"]} for r in page["values"])
            if page.get("isLast") or len(resources) >= page["total"]:
                return identity["accountId"], identity["displayName"], resources
            require(page["values"], "Incomplete Jira inventory", 503)
        raise IntegrationError("Jira inventory limit reached")

    def verify_git(self, repo, write, public_key=""):
        """Re-resolve the saved repository and, for SSH, its user's registered key."""
        github = self.provider == "github"
        path = (
            "/repos/" + "/".join(map(part, repo["name"].split("/")))
            if github
            else "/projects/" + part(repo["id"])
        )
        current = git_resource(self.provider, self.get(path))
        require(
            current["id"] == repo["id"]
            and current["name"] == repo["name"]
            and current["write" if write else "read"] is not False,
            "Repository or access changed. Reconnect in Settings.",
            403,
        )
        if public_key:
            require(self.account["auth"] != "installation", "Use HTTPS for a GitHub App installation", 403)
            user = self.account["identity"] if github else self.account["subject"]
            keys = self.pages("/users/" + part(user) + "/keys")
            require(
                any(
                    " ".join(k["key"].split()[:2]) == public_key and k.get("usage_type") != "signing"
                    for k in keys
                ),
                "The SSH identity does not belong to this account",
                403,
            )
        return current

    def scan(self, resource, *, since="", history=False, jql=""):
        key = part(resource["id"])
        if self.provider == "github":
            path = "/repositories/" + key
            params = {"state": "all" if since or history else "open", "sort": "updated", "direction": "asc"}
            if since:
                params["since"] = since
            for row in self.pages(path + "/issues", **params):
                if "pull_request" in row:
                    continue
                yield normalized(
                    row,
                    row["number"],
                    row.get("type") or {},
                    row["state"] == "closed",
                    url=row["html_url"],
                    labels=[x["name"] for x in row["labels"]],
                    assignee=(row.get("assignee") or {}).get("login", ""),
                    parent=row.get("parent_issue_id"),
                    comments=row.get("comments", 0),
                )
        elif self.provider == "gitlab":
            params = {
                "state": "all" if since or history else "opened",
                "scope": "all",
                "order_by": "updated_at",
                "sort": "asc",
            }
            if since:
                params["updated_after"] = since
            for row in self.pages(f"/projects/{key}/issues", **params):
                require(str(row["project_id"]) == resource["id"], "Unexpected GitLab project", 403)
                epic = row.get("epic") or {}
                group = (
                    {"id": str(epic["id"]), "name": text(epic["title"])}
                    if epic.get("id") and epic.get("title")
                    else {}
                )
                yield normalized(
                    row,
                    row["iid"],
                    {"name": row.get("issue_type", "")},
                    row["state"] == "closed",
                    url=row["web_url"],
                    labels=row["labels"],
                    project=group,
                    assignee=(row.get("assignee") or {}).get("username", ""),
                    comments=row.get("user_notes_count", 0),
                )
        elif self.provider == "linear":
            query = """query($after:String,$filter:IssueFilter) {
              issues(first:50,after:$after,filter:$filter) {
                nodes{id identifier title description url updatedAt team{id} state{name type} parent{id}
                      project{id name} assignee{name} labels{nodes{name}}}
                pageInfo{hasNextPage endCursor}}}"""
            filters = {"team": {"id": {"eq": resource["id"]}}}
            if since:
                filters["updatedAt"] = {"gte": since}
            for row in self.linear_pages("issues", query, filter=filters):
                require(row["team"]["id"] == resource["id"], "Unexpected Linear team", 403)
                yield normalized(
                    row,
                    row["identifier"],
                    {},
                    row["state"]["type"] in {"completed", "canceled"},
                    url=row["url"],
                    labels=[x["name"] for x in row["labels"]["nodes"]],
                    parent=(row.get("parent") or {}).get("id"),
                    project=row.get("project") or {},
                    assignee=(row.get("assignee") or {}).get("name", ""),
                    status=row["state"]["name"],
                )
        else:
            yield from self.jira_items(resource, since, jql)

    def issue_path(self, resource, item):
        if self.provider == "github":
            return f"/repositories/{part(resource['id'])}/issues/{part(item['number'])}"
        if self.provider == "gitlab":
            return f"/projects/{part(resource['id'])}/issues/{part(item['number'])}"
        return self.jira + "/issue/" + part(item["remote_id"])

    def check_item(self, source, item, *, allow_newer=False):
        if self.provider == "linear":
            row = self.linear(
                """query($id:String!) { issue(id:$id) {id updatedAt team{id}} }""", id=item["remote_id"]
            )["issue"]
            require(row and row["team"]["id"] == source["id"], "Issue unavailable", 403)
            stamp = row["updatedAt"]
        else:
            row = self.get(self.issue_path(source, item))
            if self.provider == "jira":
                require(str(row["fields"]["project"]["id"]) == source["id"], "Issue moved", 403)
                stamp = row["fields"]["updated"]
            else:
                stamp = row["updated_at"]
        require(str(row["id"]) == item["remote_id"], "Issue identity changed", 403)
        require(
            allow_newer
            or datetime.fromisoformat(stamp.replace("Z", "+00:00")) == datetime.fromisoformat(item["revision"]),
            "Issue changed. Refresh the source and review the differences.",
            409,
        )

    def comments(self, source, item):
        if self.provider == "linear":
            rows = self.linear(
                """query($id:String!) {issue(id:$id) {comments(first:50) {
                nodes {id body user{name}}}}}""",
                id=item["remote_id"],
            )["issue"]["comments"]["nodes"]
        else:
            path = self.issue_path(source, item)
            if self.provider == "jira":
                rows = self.get(path + "/comment", params={"maxResults": 50})["comments"]
            else:
                rows = self.get(
                    path + ("/comments" if self.provider == "github" else "/notes"), params={"per_page": 50}
                )
        result = []
        for row in rows:
            user = row.get("user") or row.get("author") or {}
            result.append(
                {
                    "id": str(row["id"]),
                    "text": text(row.get("body")),
                    "author": user.get("login") or user.get("displayName") or user.get("name") or "",
                }
            )
        return result

    def post_comment(self, source, item, message):
        if self.provider == "linear":
            result = self.linear(
                """mutation($input:CommentCreateInput!){commentCreate(input:$input){
                success comment{id}}}""",
                input={"issueId": item["remote_id"], "body": message},
            )["commentCreate"]
            require(result["success"], "Comment unavailable", 503)
            return str(result["comment"]["id"])
        path = self.issue_path(source, item)
        if self.provider == "jira":
            payload = {
                "body": {
                    "type": "doc",
                    "version": 1,
                    "content": [{"type": "paragraph", "content": [{"type": "text", "text": message}]}],
                }
            }
            result = self.get(path + "/comment", data=payload)
        else:
            result = self.get(
                path + ("/comments" if self.provider == "github" else "/notes"), data={"body": message}
            )
        return str(result["id"])

    def close(self, source, item, transition=""):
        if self.provider == "linear":
            states = self.linear("""query($id:String!){team(id:$id){states{nodes{id type}}}}""", id=source["id"])[
                "team"
            ]["states"]["nodes"]
            require(
                any(s["id"] == transition and s["type"] == "completed" for s in states),
                "Choose an available completed Linear status",
                409,
            )
            result = self.linear(
                """mutation($id:String!,$input:IssueUpdateInput!){
                issueUpdate(id:$id,input:$input){success}}""",
                id=item["remote_id"],
                input={"stateId": transition},
            )
            require(result["issueUpdate"]["success"], "Issue update unavailable", 503)
            return
        path = self.issue_path(source, item)
        if self.provider == "jira":
            options = self.get(path + "/transitions")["transitions"]
            require(
                any(t["id"] == transition and t["to"]["statusCategory"]["key"] == "done" for t in options),
                "Choose an available Jira completion transition",
                409,
            )
            self.get(path + "/transitions", data={"transition": {"id": transition}})
        elif self.provider == "github":
            self.get(path, method="PATCH", data={"state": "closed"})
        else:
            self.get(path, method="PUT", data={"state_event": "close"})

    def change(self, source, number):
        require(str(number).isdigit() and 0 < int(number) < 2**63, "Enter a PR or MR number")
        key = part(source["id"])
        if self.provider == "github":
            row = self.get(f"/repositories/{key}/pulls/{number}")
            return {
                "number": str(row["number"]),
                "url": safe_link(row["html_url"]),
                "title": row["title"],
                "branch": row["head"]["ref"],
                "status": "merged" if row["merged"] else row["state"],
            }
        require(self.provider == "gitlab", "Select GitHub or GitLab")
        row = self.get(f"/projects/{key}/merge_requests/{number}")
        return {
            "number": str(row["iid"]),
            "url": safe_link(row["web_url"]),
            "title": row["title"],
            "branch": row["source_branch"],
            "status": row["state"],
        }

    def jira_items(self, resource, since, jql):
        require(resource["id"].isdigit(), "Invalid Jira project")
        clause = "project = " + resource["id"]
        if jql:
            require(not re.search(r"\border\s+by\b", jql, re.I), "Use a JQL filter without ORDER BY")
            clause += " AND (" + jql + ")"
        if since:
            minutes = max(2, int((time.time() - datetime.fromisoformat(since).timestamp()) / 60) + 2)
            clause += f' AND updated >= "-{minutes}m"'
        data = {
            "jql": clause + " ORDER BY updated ASC, id ASC",
            "maxResults": 100,
            "fields": "project,issuetype,summary,description,updated,status,labels,parent,assignee,subtasks".split(
                ","
            ),
        }
        for _ in range(1000):
            page = self.get(self.jira + "/search/jql", data=data)
            for row in page["issues"]:
                fields = row["fields"]
                require(str(fields["project"]["id"]) == resource["id"], "Unexpected Jira project", 403)
                status = fields["status"]
                yield normalized(
                    {"id": row["id"], "title": fields["summary"], **fields},
                    row["key"],
                    fields["issuetype"],
                    status["statusCategory"]["key"] == "done",
                    labels=fields.get("labels") or [],
                    url=self.site + "/browse/" + part(row["key"]),
                    parent=(fields.get("parent") or {}).get("id"),
                    status=status["name"],
                    children=[str(c["id"]) for c in fields.get("subtasks", [])],
                    assignee=(fields.get("assignee") or {}).get("displayName", ""),
                )
            token = page.get("nextPageToken")
            if not token:
                require(page.get("isLast", True), "Incomplete Jira page", 503)
                return
            require(token != data.get("nextPageToken"), "Invalid Jira cursor", 503)
            data["nextPageToken"] = token
        raise IntegrationError("Narrow this source before retrying", 409)


def normalized(row, number, kind, closed, *, url, labels, assignee, parent=None, status="", **extra):
    stamp = row.get("updated_at") or row.get("updatedAt") or row.get("updated")
    observed = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)
    return {
        "remote_id": str(row["id"]),
        "number": str(number),
        "title": text(row["title"]),
        "description": text(row.get("body") or row.get("description")),
        "url": safe_link(url),
        "state": "closed" if closed else "open",
        "status": status or row.get("state", ""),
        "revision": observed.isoformat(),
        "type": kind.get("name", ""),
        "type_id": str(kind.get("id", "")),
        "labels": labels,
        "assignee": assignee,
        "parent": str(parent or ""),
        **extra,
    }
