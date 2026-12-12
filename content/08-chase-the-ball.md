---
title: Chase the ball
group: Examples
slug: example
lang_switch: true
---

## 1. Set the heading target

Point the robot at the other team's goal when it starts.

```js
heading.setTarget()
```

```python
heading.set_target()
```

## 2. Add a forever loop

Blocks inside forever run again and again.

```js
heading.setTarget()
basic.forever(function () {

})
```

```python
heading.set_target()

def on_forever():
    pass
basic.forever(on_forever)
```

## 3. Can it see the ball?

Add an if with ball seen.

```js
heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {

    }
})
```

```python
heading.set_target()

def on_forever():
    if irBall.ball_seen():
        pass
basic.forever(on_forever)
```

## 4. No ball? Stop

Add else, then stop motors.

```js
heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {

    } else {
        tank.stop()
    }
})
```

```python
heading.set_target()

def on_forever():
    if irBall.ball_seen():
        pass
    else:
        tank.stop()
basic.forever(on_forever)
```

## 5. Ball on the right? Turn right

Ball direction over 20 means the ball is to the right.

```js
heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {
        if (irBall.direction() > 20) {
            tank.drive(300, 0)
        }
    } else {
        tank.stop()
    }
})
```

```python
heading.set_target()

def on_forever():
    if irBall.ball_seen():
        if irBall.direction() > 20:
            tank.drive(300, 0)
    else:
        tank.stop()
basic.forever(on_forever)
```

## 6. Ball on the left? Turn left

Under -20 means the ball is to the left.

```js
heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {
        if (irBall.direction() > 20) {
            tank.drive(300, 0)
        } else if (irBall.direction() < -20) {
            tank.drive(0, 300)
        }
    } else {
        tank.stop()
    }
})
```

```python
heading.set_target()

def on_forever():
    if irBall.ball_seen():
        if irBall.direction() > 20:
            tank.drive(300, 0)
        elif irBall.direction() < -20:
            tank.drive(0, 300)
    else:
        tank.stop()
basic.forever(on_forever)
```

## 7. Otherwise, drive forward

The ball is ahead, so go for it.

```js
heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {
        if (irBall.direction() > 20) {
            tank.drive(300, 0)
        } else if (irBall.direction() < -20) {
            tank.drive(0, 300)
        } else {
            tank.drive(400, 400)
        }
    } else {
        tank.stop()
    }
})
```

```python
heading.set_target()

def on_forever():
    if irBall.ball_seen():
        if irBall.direction() > 20:
            tank.drive(300, 0)
        elif irBall.direction() < -20:
            tank.drive(0, 300)
        else:
            tank.drive(400, 400)
    else:
        tank.stop()
basic.forever(on_forever)
```

## 8. Try it

Download to the micro:bit, switch the robot on and roll the ball past it.

## Try next

- Watch ball direction and ball strength in Show data Device as you move the ball.
- Turn more smoothly: left 300 + direction × 4, right 300 - direction × 4.
- Slow down when ball strength is high, so you don't push the ball away.
- Can't see the ball? Use heading error to turn back to face the goal.
