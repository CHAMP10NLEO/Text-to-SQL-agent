import random
from datetime import datetime,timedelta
from pathlib import Path
import pandas as pd
from sqlmodel import Field,Session,SQLModel,create_engine

#使用SQLmodel定义4张表结构（ORM模型）
class User(SQLModel, table=True):
    __tablename__: str = "users"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    city: str
    signup_date: str

class Product(SQLModel, table=True):
    __tablename__: str = "products"

    id: int | None = Field(default=None, primary_key=True)
    name: str 
    category: str
    price: float

class Order(SQLModel, table=True):
    __tablename__: str = "orders"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(foreign_key="users.id")
    order_date: str
    status: str 
    total_amount: float

class OrderItem(SQLModel, table=True):
    __tablename__: str = "order_items"

    id: int | None = Field(default=None, primary_key=True)
    order_id: int | None = Field(foreign_key="orders.id")
    product_id: int | None = Field(foreign_key="products.id")
    quantity: int 
    unit_price: float

def init_ecommerce_db(db_path: str) -> None:
    """使用SQLModel初始化电商模拟SQlite数据库（若已存在则跳过）"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return

    random.seed(42)
    engine = create_engine(f"sqlite:///{path.as_posix()}")

    #自动根据上面的类创建所有表
    SQLModel.metadata.create_all(engine)

    cities = ["北京", "上海", "杭州", "深圳", "成都"]
    base_date = datetime(2026, 1, 1)

    with Session(engine) as session:
        #插入30个用户
        users = [
            User(
                name=f"用户_{i}",
                city=random.choice(cities),
                signup_date=(base_date + timedelta(days=random.randint(0, 180))).strftime(
                    "%Y-%m-%d"
                )
            )
            for i in range(1,31)
        ]
        session.add_all(users)
    
        #插入12个商品
        product_specs = [
            ("无线降噪耳机", "数码", 899.0),
            ("机械键盘", "数码", 459.0),
            ("4K 显示器", "数码", 2199.0),
            ("人体工学椅", "家居", 1499.0),
            ("护眼台灯", "家居", 299.0),
            ("智能保温杯", "家居", 159.0),
            ("冲锋衣", "服饰", 699.0),
            ("跑鞋", "服饰", 549.0),
            ("双肩背包", "服饰", 329.0),
            ("手冲咖啡壶", "食品饮料", 269.0),
            ("精品咖啡豆", "食品饮料", 128.0),
            ("乌龙茶礼盒", "食品饮料", 198.0),
        ]
        products = [
            Product(name=name, category=cat, price=price)
            for name, cat, price in product_specs
        ]
        session.add_all(products)
        session.flush()

        #插入200条订单及明细
        statuses = ["completed", "completed", "completed", "paid", "cancelled"]
        for _ in range(200):
            user = random.choice(users)
            order_dt = base_date + timedelta(days=random.randint(180, 340))
            status = random.choice(statuses)

            chosen_products = random.sample(products, random.randint(1, 3))
            total = 0.0
            pending_items: list[tuple[int|None, int, float]] = []
            for prod in chosen_products:
                qty = random.randint(1, 4)
                total += qty * prod.price
                pending_items.append((prod.id, qty, prod.price))

            order = Order(
                user_id=user.id,
                order_date=order_dt.strftime("%Y-%m-%d"),
                status=status,
                total_amount=round(total,2)
            )
            session.add(order)
            session.flush()

            order_items = [
                OrderItem(
                    order_id=order.id,
                    product_id=pid,
                    quantity=qty,
                    unit_price=unit_price
                )
                for pid, qty, unit_price in pending_items
            ]
            session.add_all(order_items)

        session.commit()


def import_csv_to_db(csv_path: str, table_name: str, db_path: str) -> int:
    """将CSV文件导入SQLite指定表，返回导入行数"""
    df = pd.read_csv(csv_path)
    engine = create_engine(f"sqlite:///{Path(db_path).as_posix()}")
    df.to_sql(table_name, engine, if_exists="replace" ,index=False)
    return len(df)
