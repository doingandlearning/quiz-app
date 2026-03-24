#!/usr/bin/env python3

#!/usr/bin/env python3
"""
Real-time Quiz Application
Supports multiple students with WebSocket communication
Admin can monitor and control quiz progress
"""

from flask import Flask, render_template, request, jsonify, session
from flask_socketio import SocketIO, emit, join_room, leave_room
import csv
import uuid
from datetime import datetime
import os
from pathlib import Path

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-change-this'
socketio = SocketIO(app, cors_allowed_origins="*")

# Global state
quiz_state = {
    'participants': {},  # {session_id: {'name': str, 'sid': str, 'ready': bool, 'answers': []}}
    'questions': [],
    'current_question': -1,  # -1 means not started
    'quiz_active': False,
    'quiz_started': False,
    'selected_quiz': None
}


def list_available_quizzes():
    """Return available CSV quizzes from questions/ folder."""
    questions_dir = Path(__file__).parent / 'questions'
    if not questions_dir.exists():
        return []

    quizzes = []
    for csv_path in sorted(questions_dir.glob('*.csv')):
        quizzes.append({
            'id': csv_path.name,
            'name': csv_path.stem.replace('-', ' ').replace('_', ' ').title()
        })
    return quizzes


def load_questions(csv_file=None):
    """Load questions from selected CSV file."""
    available = list_available_quizzes()
    selected_file = csv_file or (available[0]['id'] if available else 'questions.csv')
    csv_path = Path(__file__).parent / 'questions' / selected_file

    questions = []
    try:
        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                questions.append({
                    'question': row['question'],
                    'option_a': row['option_a'],
                    'option_b': row['option_b'],
                    'option_c': row['option_c'],
                    'option_d': row['option_d'],
                    'correct_answer': row['correct_answer'].upper(),
                    'time_seconds': int(row['time_seconds'])
                })
        quiz_state['questions'] = questions
        quiz_state['selected_quiz'] = selected_file
        print(f"Loaded {len(questions)} questions from {selected_file}")
        return True
    except FileNotFoundError:
        print(f"Warning: {selected_file} not found. Using sample questions.")
        # Sample questions for testing
        quiz_state['questions'] = [
            {
                'question': 'What is the capital of France?',
                'option_a': 'London',
                'option_b': 'Paris',
                'option_c': 'Berlin',
                'option_d': 'Madrid',
                'correct_answer': 'B',
                'time_seconds': 15
            },
            {
                'question': 'Which planet is known as the Red Planet?',
                'option_a': 'Venus',
                'option_b': 'Jupiter',
                'option_c': 'Mars',
                'option_d': 'Saturn',
                'correct_answer': 'C',
                'time_seconds': 10
            }
        ]
        quiz_state['selected_quiz'] = None
        return False


def reset_quiz_progress():
    """Reset quiz progress so a new quiz can be started."""
    quiz_state['quiz_active'] = False
    quiz_state['quiz_started'] = False
    quiz_state['current_question'] = -1

    for participant in quiz_state['participants'].values():
        participant['answers'] = []


@app.route('/')
def participant():
    """Participant page"""
    return render_template('participant.html')


@app.route('/admin')
def admin():
    """Admin page"""
    return render_template('admin.html')


@socketio.on('connect')
def handle_connect():
    """Handle client connection"""
    print(f"Client connected: {request.sid}")


@socketio.on('disconnect')
def handle_disconnect():
    """Handle client disconnection"""
    sid = request.sid
    # Find and remove participant
    for participant_id, data in list(quiz_state['participants'].items()):
        if data.get('sid') == sid:
            name = data.get('name', 'Unknown')
            del quiz_state['participants'][participant_id]
            print(f"Participant disconnected: {name}")
            emit('participant_update', {
                'participants': get_participant_summary()
            }, broadcast=True, room='admin')
            break


@socketio.on('join_admin')
def handle_join_admin():
    """Admin joins the admin room"""
    join_room('admin')
    emit('participant_update', {
        'participants': get_participant_summary()
    })
    emit('quiz_status', {
        'quiz_started': quiz_state['quiz_started'],
        'quiz_active': quiz_state['quiz_active'],
        'current_question': quiz_state['current_question'],
        'total_questions': len(quiz_state['questions']),
        'selected_quiz': quiz_state['selected_quiz'],
        'available_quizzes': list_available_quizzes()
    })


@socketio.on('set_quiz')
def handle_set_quiz(data):
    """Admin selects which quiz CSV to use."""
    quiz_id = data.get('quiz_id')
    valid_quiz_ids = {q['id'] for q in list_available_quizzes()}

    if quiz_id not in valid_quiz_ids:
        emit('error', {'message': 'Invalid quiz selection'})
        return

    if quiz_state['quiz_active']:
        emit('error', {'message': 'Cannot change quiz while a quiz is active'})
        return

    if not load_questions(quiz_id):
        emit('error', {'message': 'Failed to load selected quiz'})
        return

    reset_quiz_progress()

    emit('quiz_status', {
        'quiz_started': quiz_state['quiz_started'],
        'quiz_active': quiz_state['quiz_active'],
        'current_question': quiz_state['current_question'],
        'total_questions': len(quiz_state['questions']),
        'selected_quiz': quiz_state['selected_quiz'],
        'available_quizzes': list_available_quizzes()
    }, broadcast=True, room='admin')

    emit('participant_update', {
        'participants': get_participant_summary()
    }, broadcast=True, room='admin')

    emit('quiz_reset', {}, broadcast=True)

    print(f"Selected quiz: {quiz_id}")


@socketio.on('register_participant')
def handle_register(data):
    """Register a new participant"""
    name = data.get('name', '').strip()
    if not name:
        emit('error', {'message': 'Name is required'})
        return

    participant_id = str(uuid.uuid4())
    quiz_state['participants'][participant_id] = {
        'name': name,
        'sid': request.sid,
        'ready': True,
        'answers': [],
        'connected_at': datetime.now().isoformat()
    }

    # Send participant their ID
    emit('registered', {
        'participant_id': participant_id,
        'name': name,
        'quiz_started': quiz_state['quiz_started']
    })

    # Notify admin
    emit('participant_update', {
        'participants': get_participant_summary()
    }, broadcast=True, room='admin')

    print(f"Participant registered: {name} (ID: {participant_id})")


@socketio.on('start_quiz')
def handle_start_quiz():
    """Admin starts the quiz"""
    if quiz_state['quiz_started']:
        emit('error', {'message': 'Quiz already started'})
        return

    if len(quiz_state['participants']) == 0:
        emit('error', {'message': 'No participants ready'})
        return

    if len(quiz_state['questions']) == 0:
        emit('error', {'message': 'No questions loaded'})
        return

    quiz_state['quiz_started'] = True
    quiz_state['quiz_active'] = True
    quiz_state['current_question'] = 0

    # Reset all participant answers
    for participant in quiz_state['participants'].values():
        participant['answers'] = []

    # Notify everyone
    emit('quiz_started', {}, broadcast=True)

    # Send first question
    send_current_question()

    print("Quiz started!")


@socketio.on('submit_answer')
def handle_submit_answer(data):
    """Participant submits an answer"""
    participant_id = data.get('participant_id')
    answer = data.get('answer', '').upper()
    question_index = data.get('question_index')

    if participant_id not in quiz_state['participants']:
        emit('error', {'message': 'Invalid participant'})
        return

    if question_index != quiz_state['current_question']:
        emit('error', {'message': 'Invalid question'})
        return

    participant = quiz_state['participants'][participant_id]

    # Store answer (allow overwrite if submitted again before time runs out)
    while len(participant['answers']) <= question_index:
        participant['answers'].append(None)

    participant['answers'][question_index] = answer

    print(f"{participant['name']} answered: {answer}")

    # Update admin dashboard
    emit('participant_update', {
        'participants': get_participant_summary()
    }, broadcast=True, room='admin')

    emit('answer_recorded', {'success': True})


@socketio.on('next_question')
def handle_next_question():
    """Admin moves to next question"""
    if quiz_state['current_question'] < len(quiz_state['questions']) - 1:
        quiz_state['current_question'] += 1
        send_current_question()
    else:
        end_quiz()


@socketio.on('end_quiz')
def handle_end_quiz():
    """Admin ends the quiz early"""
    end_quiz()


def send_current_question():
    """Send current question to all participants"""
    if quiz_state['current_question'] >= len(quiz_state['questions']):
        return

    question = quiz_state['questions'][quiz_state['current_question']]

    # Don't send correct answer to participants
    participant_question = {
        'question': question['question'],
        'option_a': question['option_a'],
        'option_b': question['option_b'],
        'option_c': question['option_c'],
        'option_d': question['option_d'],
        'time_seconds': question['time_seconds'],
        'question_number': quiz_state['current_question'] + 1,
        'total_questions': len(quiz_state['questions'])
    }

    # Send to participants
    emit('new_question', participant_question, broadcast=True, include_self=False)

    # Send to admin (includes correct answer)
    admin_question = participant_question.copy()
    admin_question['correct_answer'] = question['correct_answer']
    emit('admin_question_update', admin_question, room='admin')

    print(f"Sent question {quiz_state['current_question'] + 1}/{len(quiz_state['questions'])}")


def end_quiz():
    """End the quiz and show results"""
    quiz_state['quiz_active'] = False

    results = calculate_results()

    emit('quiz_ended', {}, broadcast=True)
    emit('quiz_results', results, room='admin')

    print("Quiz ended!")


def calculate_results():
    """Calculate quiz results"""
    results = {
        'participants': [],
        'questions': []
    }

    # Prepare questions with correct answers
    for i, q in enumerate(quiz_state['questions']):
        results['questions'].append({
            'number': i + 1,
            'question': q['question'],
            'correct_answer': q['correct_answer'],
            'options': {
                'A': q['option_a'],
                'B': q['option_b'],
                'C': q['option_c'],
                'D': q['option_d']
            }
        })

    # Calculate participant scores
    for participant_id, participant in quiz_state['participants'].items():
        answers = participant.get('answers', [])
        score = 0

        answer_details = []
        for i, question in enumerate(quiz_state['questions']):
            user_answer = answers[i] if i < len(answers) else None
            correct = user_answer == question['correct_answer']
            if correct:
                score += 1

            answer_details.append({
                'question_number': i + 1,
                'user_answer': user_answer,
                'correct_answer': question['correct_answer'],
                'is_correct': correct
            })

        results['participants'].append({
            'name': participant['name'],
            'score': score,
            'total': len(quiz_state['questions']),
            'answers': answer_details
        })

    # Sort by score (highest first)
    results['participants'].sort(key=lambda x: x['score'], reverse=True)

    return results


def get_participant_summary():
    """Get summary of all participants for admin"""
    summary = []
    for participant_id, data in quiz_state['participants'].items():
        answers = data.get('answers', [])
        summary.append({
            'id': participant_id,
            'name': data['name'],
            'ready': data['ready'],
            'answers_count': len([a for a in answers if a is not None]),
            'current_answer': answers[quiz_state['current_question']] if quiz_state['current_question'] >= 0 and quiz_state['current_question'] < len(answers) else None
        })
    return summary


if __name__ == '__main__':
    # Load questions
    load_questions()

    print("\n" + "="*50)
    print("Quiz Application Starting")
    print("="*50)
    print(f"Loaded {len(quiz_state['questions'])} questions")
    print("\nAccess URLs:")
    print("  Participant: http://localhost:5050/")
    print("  Admin:       http://localhost:5050/admin")
    print("="*50 + "\n")

    socketio.run(app, debug=True, host='0.0.0.0', port=5050)
