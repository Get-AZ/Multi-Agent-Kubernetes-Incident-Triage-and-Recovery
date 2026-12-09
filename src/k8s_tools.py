from kubernetes import client, config


def get_ro_clients(namespace: str = "prod-sim") -> tuple[client.AppsV1Api, client.CoreV1Api]:
    config.load_kube_config()
    api_client = client.ApiClient()
    api_client.configuration.api_key_prefix["authorization"] = "Bearer"
    api_client.set_default_header("Impersonate-User", f"system:serviceaccount:{namespace}:incident-triage-ro")
    return client.AppsV1Api(api_client), client.CoreV1Api(api_client)


def get_deployment_snapshot(namespace: str, name: str) -> dict:
    apps_api, _ = get_ro_clients(namespace)
    dep = apps_api.read_namespaced_deployment(name=name, namespace=namespace)
    annotations = dep.metadata.annotations or {}
    return {
        "name": dep.metadata.name,
        "namespace": dep.metadata.namespace,
        "uid": dep.metadata.uid,
        "revision": int(annotations.get("deployment.kubernetes.io/revision", "0")),
        "replicas": dep.spec.replicas,
        "ready_replicas": dep.status.ready_replicas or 0,
        "available_replicas": dep.status.available_replicas or 0,
        "unavailable_replicas": dep.status.unavailable_replicas or 0,
    }


def get_pod_diagnostics(namespace: str, label_selector: str = "app=checkout-api", tail_lines: int = 30) -> list[dict]:
    _, core_api = get_ro_clients(namespace)
    pods = core_api.list_namespaced_pod(namespace=namespace, label_selector=label_selector).items
    results = []
    for pod in pods:
        pod_name = pod.metadata.name
        ready = all(
            (cond.status == "True")
            for cond in (pod.status.conditions or [])
            if cond.type == "Ready"
        )
        try:
            logs = core_api.read_namespaced_pod_log(
                name=pod_name,
                namespace=namespace,
                tail_lines=tail_lines,
            )
        except client.ApiException as exc:
            logs = f"<log read error: {exc.status}>"
        results.append({
            "pod_name": pod_name,
            "phase": pod.status.phase,
            "ready": ready,
            "logs_tail": logs,
        })
    return results


def get_recent_events(namespace: str, limit: int = 20) -> list[dict]:
    _, core_api = get_ro_clients(namespace)
    events = core_api.list_namespaced_event(namespace=namespace).items
    events_sorted = sorted(
        events,
        key=lambda e: e.last_timestamp or e.event_time or e.metadata.creation_timestamp,
        reverse=True,
    )[:limit]
    return [
        {
            "kind": ev.involved_object.kind,
            "name": ev.involved_object.name,
            "reason": ev.reason,
            "message": ev.message,
            "count": ev.count,
        }
        for ev in events_sorted
    ]