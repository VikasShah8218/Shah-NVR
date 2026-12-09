"""Make the two node-authentication secrets (docs/NODE_AUTH_PLAN.md).

    py tools/node_secrets.py

NODE_AUTH_SECRET goes in central_manager/.env only. NODE_ENROLL_SECRET goes in central's .env AND every media node's
.env. Never commit them. Then set NODE_AUTH=log on central and the nodes, check the Nodes page, then NODE_AUTH=enforce.
"""

import secrets


def main() -> None:
    print("# central_manager/.env")
    print(f"NODE_AUTH_SECRET={secrets.token_urlsafe(48)}")
    enroll = secrets.token_urlsafe(48)
    print(f"NODE_ENROLL_SECRET={enroll}")
    print("NODE_AUTH=log")
    print()
    print("# media_node/.env (every node)")
    print(f"NODE_ENROLL_SECRET={enroll}")
    print("NODE_AUTH=log")


if __name__ == "__main__":
    main()
