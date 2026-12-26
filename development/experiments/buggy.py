import json

def load_users(path):
    with open(path) as f:
        data = json.load(f)
    return {u["id"]: u for u in data["users"]}

def get_active_users(users):
    return [u for u in users.values() if u["active"] == "yes"]

def main():
    users = load_users("users.json")
    active = get_active_users(users)
    print(f"Found {len(active)} active users")
    for u in active:
        print(u["name"], u["email"])

if __name__ == "__main__":
    main()
