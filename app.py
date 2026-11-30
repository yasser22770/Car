import os
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "car-auction-secret-key-2026")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///auctions.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


# ==================== نماذج قاعدة البيانات ====================

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    cars = db.relationship("Car", backref="owner", lazy=True)
    bids = db.relationship("Bid", backref="bidder", lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Car(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    make = db.Column(db.String(80), nullable=False)
    model = db.Column(db.String(80), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    mileage = db.Column(db.Integer, nullable=False)
    transmission = db.Column(db.String(40), default="أوتوماتيك")
    description = db.Column(db.Text, nullable=False)
    image_url = db.Column(db.String(500), default="")
    starting_price = db.Column(db.Float, nullable=False)
    current_price = db.Column(db.Float, nullable=False)
    min_increment = db.Column(db.Float, default=500.0)
    end_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default="active")  # active, closed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    bids = db.relationship("Bid", backref="car", lazy=True, order_by="Bid.amount.desc()", cascade="all, delete-orphan")

    @property
    def is_expired(self):
        return datetime.utcnow() >= self.end_time or self.status == "closed"

    @property
    def highest_bidder(self):
        if self.bids:
            return self.bids[0].bidder.username
        return None


class Bid(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    car_id = db.Column(db.Integer, db.ForeignKey("car.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)


# ==================== أدوات مساعدة ====================

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("يرجى تسجيل الدخول أولاً للمتابعة.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    if "user_id" in session:
        return db.session.get(User, session["user_id"])
    return None


@app.context_processor
def inject_user():
    return dict(current_user=get_current_user())


# ==================== المسارات (Routes) ====================

@app.route("/")
def index():
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "all")

    query = Car.query
    if search:
        query = query.filter(
            (Car.title.ilike(f"%{search}%")) |
            (Car.make.ilike(f"%{search}%")) |
            (Car.model.ilike(f"%{search}%"))
        )

    cars = query.order_by(Car.created_at.desc()).all()

    # تحديث حالة المزادات المنتهية تلقائياً
    updated = False
    for car in cars:
        if car.status == "active" and datetime.utcnow() >= car.end_time:
            car.status = "closed"
            updated = True
    if updated:
        db.session.commit()

    if status_filter == "active":
        cars = [c for c in cars if not c.is_expired]
    elif status_filter == "closed":
        cars = [c for c in cars if c.is_expired]

    return render_template("index.html", cars=cars, search=search, status_filter=status_filter)


@app.route("/car/<int:car_id>", methods=["GET", "POST"])
def car_detail(car_id):
    car = db.session.get(Car, car_id)
    if not car:
        flash("السيارة غير موجودة.", "danger")
        return redirect(url_for("index"))

    if car.status == "active" and datetime.utcnow() >= car.end_time:
        car.status = "closed"
        db.session.commit()

    if request.method == "POST":
        user = get_current_user()
        if not user:
            flash("يجب تسجيل الدخول لتقديم مزايدة.", "warning")
            return redirect(url_for("login"))

        if car.is_expired:
            flash("عذراً، انتهى وقت هذا المزاد.", "danger")
            return redirect(url_for("car_detail", car_id=car.id))

        if car.owner_id == user.id:
            flash("لا يمكنك المزايدة على سيارتك الخاصة.", "danger")
            return redirect(url_for("car_detail", car_id=car.id))

        try:
            bid_amount = float(request.form.get("amount", 0))
        except ValueError:
            flash("يرجى إدخال مبلغ صحيح.", "danger")
            return redirect(url_for("car_detail", car_id=car.id))

        min_required = car.current_price + car.min_increment if car.bids else car.starting_price
        if bid_amount < min_required:
            flash(f"الحد الأدنى للمزايدة المقبولة هو {min_required:,.0f} ريال.", "danger")
            return redirect(url_for("car_detail", car_id=car.id))

        new_bid = Bid(amount=bid_amount, car_id=car.id, user_id=user.id)
        car.current_price = bid_amount
        db.session.add(new_bid)
        db.session.commit()

        flash("تم تسجيل مزايدتك بنجاح!", "success")
        return redirect(url_for("car_detail", car_id=car.id))

    min_next_bid = car.current_price + car.min_increment if car.bids else car.starting_price
    return render_template("car_detail.html", car=car, min_next_bid=min_next_bid)


@app.route("/add-car", methods=["GET", "POST"])
@login_required
def add_car():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        make = request.form.get("make", "").strip()
        model = request.form.get("model", "").strip()
        year = int(request.form.get("year", 2024))
        mileage = int(request.form.get("mileage", 0))
        transmission = request.form.get("transmission", "أوتوماتيك")
        description = request.form.get("description", "").strip()
        image_url = request.form.get("image_url", "").strip()
        starting_price = float(request.form.get("starting_price", 0))
        min_increment = float(request.form.get("min_increment", 500))
        duration_hours = int(request.form.get("duration_hours", 48))

        if not title or not make or not model or starting_price <= 0:
            flash("يرجى تعبئة جميع الحقول الأساسية بشكل صحيح.", "danger")
            return redirect(url_for("add_car"))

        if not image_url:
            image_url = "https://images.unsplash.com/photo-1552519507-da3b142c6e3d?auto=format&fit=crop&w=900&q=80"

        car = Car(
            title=title,
            make=make,
            model=model,
            year=year,
            mileage=mileage,
            transmission=transmission,
            description=description or "سيارة نظيفة جاهزة للفحص والمزايدة.",
            image_url=image_url,
            starting_price=starting_price,
            current_price=starting_price,
            min_increment=min_increment,
            end_time=datetime.utcnow() + timedelta(hours=duration_hours),
            owner_id=session["user_id"],
        )
        db.session.add(car)
        db.session.commit()
        flash("تم إضافة السيارة إلى المزاد بنجاح!", "success")
        return redirect(url_for("car_detail", car_id=car.id))

    return render_template("add_car.html")


@app.route("/close-auction/<int:car_id>", methods=["POST"])
@login_required
def close_auction(car_id):
    car = db.session.get(Car, car_id)
    user = get_current_user()
    if car and (car.owner_id == user.id or user.is_admin):
        car.status = "closed"
        db.session.commit()
        flash("تم إنهاء المزاد وإغلاقه.", "info")
    return redirect(url_for("car_detail", car_id=car_id))


@app.route("/dashboard")
@login_required
def dashboard():
    user = get_current_user()
    my_cars = Car.query.filter_by(owner_id=user.id).order_by(Car.created_at.desc()).all()
    my_bids = Bid.query.filter_by(user_id=user.id).order_by(Bid.created_at.desc()).all()
    return render_template("dashboard.html", my_cars=my_cars, my_bids=my_bids)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or len(password) < 4:
            flash("يرجى إدخال اسم مستخدم وبريد إلكتروني وكلمة مرور لا تقل عن 4 أحرف.", "danger")
            return redirect(url_for("register"))

        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash("اسم المستخدم أو البريد الإلكتروني مسجل مسبقاً.", "danger")
            return redirect(url_for("register"))

        user = User(username=username, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        session["user_id"] = user.id
        flash("تم إنشاء الحساب وتسجيل الدخول بنجاح!", "success")
        return redirect(url_for("index"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if user and user.check_password(password):
            session["user_id"] = user.id
            flash(f"مرحباً بعودتك، {user.username}!", "success")
            return redirect(url_for("index"))

        flash("البريد الإلكتروني أو كلمة المرور غير صحيحة.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("user_id", None)
    flash("تم تسجيل الخروج.", "info")
    return redirect(url_for("index"))


# ==================== بيانات تجريبية أولية ====================

def seed_initial_data():
    if User.query.first():
        return

    admin = User(username="yasser_admin", email="admin@auctions.com", is_admin=True)
    admin.set_password("123456")

    bidder1 = User(username="saud_auto", email="saud@auctions.com")
    bidder1.set_password("123456")

    bidder2 = User(username="khalid_motors", email="khalid@auctions.com")
    bidder2.set_password("123456")

    db.session.add_all([admin, bidder1, bidder2])
    db.session.commit()

    sample_cars = [
        Car(
            title="تويوتا لاندكروزر GXR 2023 فل كامل",
            make="Toyota",
            model="Land Cruiser",
            year=2023,
            mileage=34000,
            transmission="أوتوماتيك",
            description="بحالة الوكالة، صيانة منتظمة، خالي من الحوادث والرش، فتحة سقف وثلاجة وشاشات خلفية.",
            image_url="https://images.unsplash.com/photo-1533473359331-0135ef1b58bf?auto=format&fit=crop&w=900&q=80",
            starting_price=210000,
            current_price=215000,
            min_increment=2000,
            end_time=datetime.utcnow() + timedelta(days=3),
            owner_id=admin.id,
        ),
        Car(
            title="مرسيدس E300 AMG 2022",
            make="Mercedes-Benz",
            model="E300",
            year=2022,
            mileage=41000,
            transmission="أوتوماتيك",
            description="كت AMG أصلي، سقف بانوراما، كاميرات 360 درجة، إضاءة محيطية، نظيفة جداً.",
            image_url="https://images.unsplash.com/photo-1618843479313-40f8afb4b4d8?auto=format&fit=crop&w=900&q=80",
            starting_price=165000,
            current_price=168000,
            min_increment=1500,
            end_time=datetime.utcnow() + timedelta(days=2),
            owner_id=admin.id,
        ),
        Car(
            title="فورد موستنج GT V8 2021",
            make="Ford",
            model="Mustang GT",
            year=2021,
            mileage=29000,
            transmission="أوتوماتيك",
            description="محرك 8 سلندر 5.0 لتر، نظام عادم رياضي، مقاعد جلد تبريد وتسخين.",
            image_url="https://images.unsplash.com/photo-1584345604476-8ec5e12e42dd?auto=format&fit=crop&w=900&q=80",
            starting_price=125000,
            current_price=125000,
            min_increment=1000,
            end_time=datetime.utcnow() + timedelta(hours=36),
            owner_id=bidder1.id,
        ),
    ]
    db.session.add_all(sample_cars)
    db.session.commit()

    b1 = Bid(amount=215000, car_id=sample_cars[0].id, user_id=bidder1.id)
    b2 = Bid(amount=168000, car_id=sample_cars[1].id, user_id=bidder2.id)
    db.session.add_all([b1, b2])
    db.session.commit()


with app.app_context():
    db.create_all()
    seed_initial_data()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
    from werkzeug.utils import secure_filename

UPLOAD_FOLDER = os.path.join("static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
