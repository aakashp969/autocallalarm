import os
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, jsonify, flash
from flask_sqlalchemy import SQLAlchemy
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Flask app setup
app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-secret-key')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///wake_up_call.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Initialize DB
db = SQLAlchemy(app)

# Scheduler
scheduler = BackgroundScheduler()
scheduler.start()

# Twilio configuration
TWILIO_ACCOUNT_SID = os.getenv('TWILIO_ACCOUNT_SID', '')
TWILIO_AUTH_TOKEN = os.getenv('TWILIO_AUTH_TOKEN', '')
TWILIO_FROM_NUMBER = os.getenv('TWILIO_FROM_NUMBER', '')
TWILIO_SMS_FROM = os.getenv('TWILIO_SMS_FROM', TWILIO_FROM_NUMBER)
BASE_URL = os.getenv('BASE_URL', 'http://localhost:5000')

# Database models
class Schedule(db.Model):
    __tablename__ = 'schedules'
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(10), nullable=False)  # YYYY-MM-DD
    time = db.Column(db.String(5), nullable=False)   # HH:MM (24h)
    message = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    contacts = db.relationship('Contact', backref='schedule', cascade='all, delete-orphan')

class Contact(db.Model):
    __tablename__ = 'contacts'
    id = db.Column(db.Integer, primary_key=True)
    schedule_id = db.Column(db.Integer, db.ForeignKey('schedules.id'), nullable=False)
    phone_number = db.Column(db.String(20), nullable=False)

class CallLog(db.Model):
    __tablename__ = 'call_logs'
    id = db.Column(db.Integer, primary_key=True)
    phone_number = db.Column(db.String(20), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(50), nullable=False)
    schedule_id = db.Column(db.Integer, nullable=True)

# Utility: create twilio client

def twilio_client():
    if not TWILIO_ACCOUNT_SID or not TWILIO_AUTH_TOKEN:
        return None
    return Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

# TwiML endpoint to speak a message
@app.route('/twiml/<int:schedule_id>')
def twiml(schedule_id):
    sched = Schedule.query.get(schedule_id)
    message = (sched.message or 'Hello! This is your wake-up reminder. Please wake up now.') if sched else 'Hello! This is your wake-up reminder. Please wake up now.'
    resp = VoiceResponse()
    resp.say(message, voice='alice', language='en-US')
    resp.pause(length=1)
    resp.say('Have a great day!', voice='alice', language='en-US')
    return str(resp), 200, {'Content-Type': 'application/xml'}

# Home page
@app.route('/')
def index():
    return render_template('index.html')

# Dashboard
@app.route('/dashboard')
def dashboard():
    schedules = Schedule.query.order_by(Schedule.created_at.desc()).all()
    logs = CallLog.query.order_by(CallLog.timestamp.desc()).limit(100).all()
    return render_template('dashboard.html', schedules=schedules, logs=logs)

# API: create schedule
@app.route('/schedule', methods=['POST'])
def create_schedule():
    data = request.form
    date = data.get('date')
    time_ = data.get('time')
    message = data.get('message') or ''
    numbers = request.form.getlist('phone_numbers[]') or []

    if not date or not time_ or not numbers:
        flash('Date, time, and at least one phone number are required.', 'error')
        return redirect(url_for('index'))

    # Validate datetime
    try:
        scheduled_dt = datetime.strptime(f"{date} {time_}", '%Y-%m-%d %H:%M')
    except ValueError:
        flash('Invalid date/time format.', 'error')
        return redirect(url_for('index'))

    sched = Schedule(date=date, time=time_, message=message)
    db.session.add(sched)
    db.session.flush()

    for n in numbers:
        n = n.strip()
        if n:
            db.session.add(Contact(schedule_id=sched.id, phone_number=n))

    db.session.commit()

    # Schedule job and optional SMS pre-alert
    schedule_jobs_for_schedule(sched)

    flash('Wake-up schedule created successfully.', 'success')
    return redirect(url_for('dashboard'))

# API: delete schedule
@app.route('/schedule/<int:schedule_id>/delete', methods=['POST'])
def delete_schedule(schedule_id):
    sched = Schedule.query.get_or_404(schedule_id)
    # remove existing scheduled jobs
    remove_jobs_for_schedule(schedule_id)
    db.session.delete(sched)
    db.session.commit()
    flash('Schedule deleted.', 'success')
    return redirect(url_for('dashboard'))

# API: edit schedule (simple replace)
@app.route('/schedule/<int:schedule_id>/edit', methods=['POST'])
def edit_schedule(schedule_id):
    sched = Schedule.query.get_or_404(schedule_id)
    data = request.form
    date = data.get('date')
    time_ = data.get('time')
    message = data.get('message') or ''
    numbers = request.form.getlist('phone_numbers[]') or []

    try:
        scheduled_dt = datetime.strptime(f"{date} {time_}", '%Y-%m-%d %H:%M')
    except Exception:
        flash('Invalid date/time.', 'error')
        return redirect(url_for('dashboard'))

    sched.date = date
    sched.time = time_
    sched.message = message

    # replace contacts
    Contact.query.filter_by(schedule_id=schedule_id).delete()
    for n in numbers:
        n = n.strip()
        if n:
            db.session.add(Contact(schedule_id=schedule_id, phone_number=n))
    db.session.commit()

    # reschedule
    remove_jobs_for_schedule(schedule_id)
    schedule_jobs_for_schedule(sched)

    flash('Schedule updated.', 'success')
    return redirect(url_for('dashboard'))

# Manual call trigger
@app.route('/schedule/<int:schedule_id>/call_now', methods=['POST'])
def call_now(schedule_id):
    sched = Schedule.query.get_or_404(schedule_id)
    run_call_job(schedule_id)
    flash('Manual call started.', 'success')
    return redirect(url_for('dashboard'))

# Test call endpoint
@app.route('/test_call', methods=['POST'])
def test_call():
    number = request.form.get('test_number')
    if not number:
        flash('Test number required.', 'error')
        return redirect(url_for('index'))
    # Create a temp schedule for message
    sched = Schedule(date=datetime.utcnow().strftime('%Y-%m-%d'), time=datetime.utcnow().strftime('%H:%M'), message='This is a test wake-up call.')
    db.session.add(sched)
    db.session.flush()
    db.session.add(Contact(schedule_id=sched.id, phone_number=number))
    db.session.commit()
    run_call_job(sched.id)
    flash('Test call initiated.', 'success')
    return redirect(url_for('dashboard'))

# Twilio status callback to log result
@app.route('/twilio/status', methods=['POST'])
def twilio_status():
    from_number = request.form.get('To')
    call_status = request.form.get('CallStatus')
    schedule_id = request.args.get('schedule_id', type=int)
    db.session.add(CallLog(phone_number=from_number or 'unknown', status=call_status or 'unknown', schedule_id=schedule_id))
    db.session.commit()
    return ('', 204)

# Internal: schedule jobs

def schedule_jobs_for_schedule(sched: 'Schedule'):
    # schedule main call
    run_at = datetime.strptime(f"{sched.date} {sched.time}", '%Y-%m-%d %H:%M')
    job_id = f"call-{sched.id}"
    scheduler.add_job(run_call_job, trigger=DateTrigger(run_date=run_at), id=job_id, replace_existing=True, args=[sched.id])
    # schedule pre-SMS one minute earlier (bonus)
    sms_at = run_at - timedelta(minutes=1)
    if sms_at > datetime.utcnow():
        sms_job_id = f"sms-{sched.id}"
        scheduler.add_job(send_pre_sms, trigger=DateTrigger(run_date=sms_at), id=sms_job_id, replace_existing=True, args=[sched.id])


def remove_jobs_for_schedule(schedule_id: int):
    for prefix in ['call-', 'sms-']:
        job_id = f"{prefix}{schedule_id}"
        try:
            scheduler.remove_job(job_id)
        except Exception:
            pass

# Job: send SMS alerts

def send_pre_sms(schedule_id: int):
    client = twilio_client()
    if not client:
        return
    contacts = Contact.query.filter_by(schedule_id=schedule_id).all()
    for c in contacts:
        try:
            client.messages.create(
                to=c.phone_number,
                from_=TWILIO_SMS_FROM,
                body='Wake-up call in 1 minute.'
            )
        except Exception as e:
            db.session.add(CallLog(phone_number=c.phone_number, status=f'sms-failed: {e}', schedule_id=schedule_id))
            db.session.commit()

# Core job: place calls with retry once if not answered

def run_call_job(schedule_id: int):
    client = twilio_client()
    contacts = Contact.query.filter_by(schedule_id=schedule_id).all()
    message_url = f"{BASE_URL}/twiml/{schedule_id}"

    for c in contacts:
        status = 'initiated'
        if not client:
            db.session.add(CallLog(phone_number=c.phone_number, status='twilio-not-configured', schedule_id=schedule_id))
            db.session.commit()
            continue
        try:
            call = client.calls.create(
                to=c.phone_number,
                from_=TWILIO_FROM_NUMBER,
                url=message_url,
                status_callback=f"{BASE_URL}/twilio/status?schedule_id={schedule_id}",
                status_callback_event=['completed']
            )
            db.session.add(CallLog(phone_number=c.phone_number, status='call-initiated', schedule_id=schedule_id))
            db.session.commit()
        except Exception as e:
            db.session.add(CallLog(phone_number=c.phone_number, status=f'call-failed: {e}', schedule_id=schedule_id))
            db.session.commit()
            continue

    # Note: Retry logic handled by Twilio status callback is limited; simple delayed retry for no-answer
    scheduler.add_job(retry_unanswered_calls, trigger=DateTrigger(run_date=datetime.utcnow()+timedelta(minutes=5)), args=[schedule_id])


def retry_unanswered_calls(schedule_id: int):
    client = twilio_client()
    if not client:
        return
    # Find numbers with last status not 'completed' (basic heuristic)
    contacts = Contact.query.filter_by(schedule_id=schedule_id).all()
    for c in contacts:
        last = CallLog.query.filter_by(schedule_id=schedule_id, phone_number=c.phone_number).order_by(CallLog.timestamp.desc()).first()
        if not last or ('no-answer' in last.status.lower() or 'failed' in last.status.lower()):
            try:
                client.calls.create(
                    to=c.phone_number,
                    from_=TWILIO_FROM_NUMBER,
                    url=f"{BASE_URL}/twiml/{schedule_id}",
                    status_callback=f"{BASE_URL}/twilio/status?schedule_id={schedule_id}",
                    status_callback_event=['completed']
                )
                db.session.add(CallLog(phone_number=c.phone_number, status='retry-call-initiated', schedule_id=schedule_id))
                db.session.commit()
            except Exception as e:
                db.session.add(CallLog(phone_number=c.phone_number, status=f'retry-failed: {e}', schedule_id=schedule_id))
                db.session.commit()

# CLI utility to initialize DB
@app.cli.command('init-db')
def init_db_cmd():
    with app.app_context():
        db.create_all()
    print('Database initialized.')

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
